-- Phase 18. Existing drafts are retained; no backfilled/guessed baselines.
begin;
create table tct_newsroom_private.draft_baselines (
 slug text not null,
 revision bigint not null,
 fingerprint text not null check(fingerprint ~ '^[0-9a-f]{64}$'),
 source_gallery jsonb not null check(jsonb_typeof(source_gallery)='array' and jsonb_array_length(source_gallery)<=30 and octet_length(source_gallery::text)<=128000),
 transition text not null check(transition in ('save','equivalent','reviewed')),
 prior_source_digest text check(prior_source_digest ~ '^[0-9a-f]{64}$'),
 primary key(slug,revision),
 foreign key(slug,revision) references tct_newsroom_private.draft_revisions(slug,revision)
);
alter table tct_newsroom_private.draft_baselines enable row level security;
revoke all on tct_newsroom_private.draft_baselines from public,anon,authenticated,service_role;

create function tct_newsroom_private.check_baseline(p_fingerprint text,p_source_gallery jsonb)
returns void language plpgsql security definer set search_path='' as $$
begin
 if p_fingerprint is null or p_fingerprint !~ '^[0-9a-f]{64}$' or
    jsonb_typeof(p_source_gallery) is distinct from 'array' or jsonb_array_length(p_source_gallery)>30
    or octet_length(p_source_gallery::text)>128000 or position('tct-media:' in p_source_gallery::text)>0
    or position('https://newsroom-staging.invalid' in p_source_gallery::text)>0 then
   raise exception 'invalid published source baseline' using errcode='22023'; end if;
end;
$$;
revoke all on function tct_newsroom_private.check_baseline(text,jsonb) from public,anon,authenticated,service_role;

-- Only the newer validated server may create a draft. Preserve the prior
-- CAS and ready-media checks; add a baseline in the very same transaction.
revoke all on function public.tct_newsroom_draft_save(text,text,text,text,text,bigint,jsonb) from public,anon,authenticated,service_role;
create function public.tct_newsroom_draft_save_v2(p_key text,p_generation text,p_slug text,p_publication_id text,
 p_source_digest text,p_expected_revision bigint,p_payload jsonb,p_fingerprint text,p_source_gallery jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare r jsonb;
begin
 perform tct_newsroom_private.editor_permission(p_key,p_generation,array['editor','publisher']);
 perform tct_newsroom_private.check_baseline(p_fingerprint,p_source_gallery);
 r:=public.tct_newsroom_draft_save(p_key,p_generation,p_slug,p_publication_id,p_source_digest,p_expected_revision,p_payload);
 insert into tct_newsroom_private.draft_baselines values(p_slug,p_expected_revision+1,p_fingerprint,p_source_gallery,'save',null);
 return r;
end;
$$;

-- Transfer only the exact prior revision and canonical route. Automatic
-- equivalence requires the durable old fingerprint; a changed/legacy source
-- requires a fresh explicitly reviewed merge. Never delete old revisions or
-- change prior approvals. Caller is the trusted validated editor server.
create function public.tct_newsroom_draft_reconcile(p_key text,p_generation text,p_slug text,p_publication_id text,
 p_prior_source_digest text,p_source_digest text,p_expected_revision bigint,p_payload jsonb,
 p_fingerprint text,p_source_gallery jsonb,p_transition text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare h tct_newsroom_private.draft_heads%rowtype; old_fingerprint text; r jsonb;
begin
 perform tct_newsroom_private.editor_permission(p_key,p_generation,array['editor','publisher']);
 perform tct_newsroom_private.check_baseline(p_fingerprint,p_source_gallery);
 if p_slug is null or p_slug !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,250}$' or
    p_prior_source_digest is null or p_prior_source_digest !~ '^[0-9a-f]{64}$' or
    p_source_digest is null or p_source_digest !~ '^[0-9a-f]{64}$' or p_prior_source_digest=p_source_digest or
    p_expected_revision is null or p_expected_revision not between 1 and 499 or
    p_transition is null or p_transition not in ('equivalent','reviewed') then
   raise exception 'invalid source reconciliation' using errcode='22023'; end if;
 perform pg_advisory_xact_lock(hashtextextended('tct-newsroom-draft:'||p_slug,15));
 select * into h from tct_newsroom_private.draft_heads d where d.slug=p_slug for update;
 if not found or h.publication_id is distinct from p_publication_id or h.revision<>p_expected_revision
    or h.source_digest<>p_prior_source_digest then
   raise exception 'stale draft or publication identity' using errcode='40001'; end if;
 if p_transition='equivalent' then
   select b.fingerprint into old_fingerprint from tct_newsroom_private.draft_baselines b
     where b.slug=p_slug and b.revision=p_expected_revision;
   if old_fingerprint is distinct from p_fingerprint or exists(
      select 1 from tct_newsroom_private.reviewed_approvals a where a.slug=p_slug and a.revision=p_expected_revision) then
      raise exception 'explicit conflict review required' using errcode='22023'; end if;
 end if;
 -- Same transaction: updating only the head and calling the original
 -- validated save cannot leave a partially reattached revision on failure.
 update tct_newsroom_private.draft_heads set source_digest=p_source_digest where slug=p_slug;
 r:=public.tct_newsroom_draft_save(p_key,p_generation,p_slug,p_publication_id,p_source_digest,p_expected_revision,p_payload);
 insert into tct_newsroom_private.draft_baselines values(p_slug,p_expected_revision+1,p_fingerprint,p_source_gallery,p_transition,p_prior_source_digest);
 return r;
end;
$$;
revoke all on function public.tct_newsroom_draft_save_v2(text,text,text,text,text,bigint,jsonb,text,jsonb),
 public.tct_newsroom_draft_reconcile(text,text,text,text,text,text,bigint,jsonb,text,jsonb,text)
 from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_draft_save_v2(text,text,text,text,text,bigint,jsonb,text,jsonb),
 public.tct_newsroom_draft_reconcile(text,text,text,text,text,text,bigint,jsonb,text,jsonb,text) to authenticated;

create or replace function public.tct_newsroom_draft_read(p_key text,p_generation text,p_slug text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
 perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
 select jsonb_build_object('slug',h.slug,'publication_id',h.publication_id,'source_digest',h.source_digest,
    'revision',h.revision,'payload',r.payload,'saved_at',r.saved_at,
    'baseline',(select jsonb_build_object('fingerprint',b.fingerprint,'source_gallery',b.source_gallery,
                                           'transition',b.transition,'prior_source_digest',b.prior_source_digest)
        from tct_newsroom_private.draft_baselines b where b.slug=h.slug and b.revision=h.revision),
    'history',(select jsonb_agg(jsonb_build_object('revision',v.revision,'saved_at',v.saved_at,
        'source_digest',v.source_digest,'generation',v.generation) order by v.revision desc)
       from tct_newsroom_private.draft_revisions v where v.slug=h.slug),
    'approved_digest',(select a.digest from tct_newsroom_private.reviewed_approvals a
       where a.slug=h.slug and a.revision=h.revision)) into result
 from tct_newsroom_private.draft_heads h join tct_newsroom_private.draft_revisions r
 on r.slug=h.slug and r.revision=h.revision where h.slug=p_slug;
 return coalesce(result,'null'::jsonb);
end;
$$;

-- Optional trusted read-only Git source refresh service. Its separate scoped
-- key advances the enabled generation, never approvals/drafts/publication.
create table tct_newsroom_private.source_backend (
 singleton boolean primary key default true check(singleton),
 enabled boolean not null default false,
 key_sha256 text not null check(key_sha256 ~ '^[0-9a-f]{64}$')
);
create table tct_newsroom_private.source_generations (
 generation text primary key check(generation ~ '^[0-9a-f]{40}$'),
 prior_generation text not null check(prior_generation ~ '^[0-9a-f]{40}$'),
 refreshed_at timestamptz not null default now()
);
alter table tct_newsroom_private.source_backend enable row level security;
alter table tct_newsroom_private.source_generations enable row level security;
revoke all on tct_newsroom_private.source_backend,tct_newsroom_private.source_generations from public,anon,authenticated,service_role;
create function public.tct_newsroom_source_switch(p_key text,p_expected_generation text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare current_gen text;
begin
 if p_key is null or p_key !~ '^[0-9a-f]{64}$' then raise exception 'source access denied' using errcode='42501'; end if;
 perform 1 from tct_newsroom_private.source_backend b where b.singleton and b.enabled
  and b.key_sha256=encode(sha256(convert_to(p_key,'UTF8')),'hex') for share;
 if not found or exists(select 1 from tct_newsroom_private.publication_backend b where b.key_sha256=encode(sha256(convert_to(p_key,'UTF8')),'hex')) then
   raise exception 'source access denied' using errcode='42501'; end if;
 if p_expected_generation is null or p_expected_generation !~ '^[0-9a-f]{40}$' or
    p_generation is null or p_generation !~ '^[0-9a-f]{40}$' or p_generation=p_expected_generation then
   raise exception 'invalid source generation' using errcode='22023'; end if;
 select generation into current_gen from tct_newsroom_private.editor_backend b where b.singleton and b.enabled
   and b.key_sha256<>encode(sha256(convert_to(p_key,'UTF8')),'hex') for update;
 if not found then raise exception 'editor backend disabled' using errcode='42501'; end if;
 -- An exact acknowledged transition can be recovered after a lost response.
 if current_gen=p_generation and exists(select 1 from tct_newsroom_private.source_generations g
    where g.generation=p_generation and g.prior_generation=p_expected_generation) then
   return jsonb_build_object('status','already_current','generation',p_generation); end if;
 if current_gen<>p_expected_generation or exists(select 1 from tct_newsroom_private.source_generations g
    where g.generation=p_generation or g.prior_generation=p_generation) then
   raise exception 'stale or previously used source generation' using errcode='40001'; end if;
 insert into tct_newsroom_private.source_generations values(p_generation,p_expected_generation,now());
 update tct_newsroom_private.editor_backend set generation=p_generation where singleton;
 return jsonb_build_object('status','advanced','generation',p_generation);
end;
$$;
revoke all on function public.tct_newsroom_source_switch(text,text,text) from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_source_switch(text,text,text) to anon;
commit;
