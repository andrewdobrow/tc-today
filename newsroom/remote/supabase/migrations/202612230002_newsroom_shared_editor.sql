-- Phase 15: isolated, disabled until a reviewed server/source is configured.
begin;
alter table tct_newsroom_private.operators drop constraint operators_role_check;
alter table tct_newsroom_private.operators add constraint operators_role_check check (role in ('reader','editor','publisher'));

create table tct_newsroom_private.editor_backend (
  singleton boolean primary key default true check (singleton),
  enabled boolean not null default false,
  key_sha256 text not null check(key_sha256 ~ '^[0-9a-f]{64}$'),
  generation text not null check(generation ~ '^[0-9a-f]{40}$')
);
-- No row/key/generation is provisioned by this migration.
create table tct_newsroom_private.draft_heads (
  slug text primary key check(slug ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,250}$'),
  publication_id text not null unique check(length(publication_id) between 1 and 512),
  source_digest text not null check(source_digest ~ '^[0-9a-f]{64}$'),
  revision bigint not null check(revision>0)
);
create table tct_newsroom_private.draft_revisions (
  slug text not null references tct_newsroom_private.draft_heads(slug),
  revision bigint not null check(revision>0),
  source_digest text not null check(source_digest ~ '^[0-9a-f]{64}$'),
  generation text not null check(generation ~ '^[0-9a-f]{40}$'),
  payload jsonb not null,
  actor uuid not null,
  saved_at timestamptz not null default now(),
  primary key(slug,revision)
);
create table tct_newsroom_private.reviewed_approvals (
  digest text primary key references tct_newsroom_private.events(digest),
  slug text not null,
  revision bigint not null,
  generation text not null,
  stage_digest text not null,
  foreign key(slug,revision) references tct_newsroom_private.draft_revisions(slug,revision),
  unique(slug,revision)
);
alter table tct_newsroom_private.editor_backend enable row level security;
alter table tct_newsroom_private.draft_heads enable row level security;
alter table tct_newsroom_private.draft_revisions enable row level security;
alter table tct_newsroom_private.reviewed_approvals enable row level security;
revoke all on all tables in schema tct_newsroom_private from public,anon,authenticated,service_role;

-- Readers and editors may read drafts. Only publishers may approve the ledger.
-- The trusted application proves it validated against the enabled source generation.
create function tct_newsroom_private.editor_permission(p_key text,p_generation text,p_roles text[])
returns text language plpgsql security definer set search_path='' as $$
declare result text;
begin
  if p_key is null or p_key !~ '^[0-9a-f]{64}$' or p_generation is null or
     p_generation !~ '^[0-9a-f]{40}$' then
    raise exception 'editor backend denied' using errcode='42501';
  end if;
  select o.role into result from tct_newsroom_private.operators o
    where o.user_id=auth.uid() and o.enabled and o.role=any(p_roles) for share;
  if not found then raise exception 'editor operator denied' using errcode='42501'; end if;
  perform 1 from tct_newsroom_private.editor_backend b where b.singleton and b.enabled
    and b.generation=p_generation and b.key_sha256=encode(sha256(convert_to(p_key,'UTF8')),'hex') for share;
  if not found then raise exception 'editor backend denied' using errcode='42501'; end if;
  return result;
end;
$$;
revoke all on function tct_newsroom_private.editor_permission(text,text,text[]) from public,anon,authenticated,service_role;

create function public.tct_newsroom_editor_access(p_key text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare level text;
begin
  level:=tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
  return jsonb_build_object('role',level,'actor',auth.uid(),'generation',p_generation);
end;
$$;

create function public.tct_newsroom_draft_index(p_key text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
  select coalesce(jsonb_agg(x order by x->>'slug'),'[]'::jsonb) into result from (
    select jsonb_build_object('slug',h.slug,'publication_id',h.publication_id,'source_digest',h.source_digest,
      'revision',h.revision,'headline',r.payload->>'headline','saved_at',r.saved_at) x
    from tct_newsroom_private.draft_heads h join tct_newsroom_private.draft_revisions r
    on r.slug=h.slug and r.revision=h.revision order by h.slug limit 5001
  ) s;
  if jsonb_array_length(result)>5000 then raise exception 'draft index capacity exceeded' using errcode='54000'; end if;
  return result;
end;
$$;

create function public.tct_newsroom_draft_read(p_key text,p_generation text,p_slug text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
  select jsonb_build_object('slug',h.slug,'publication_id',h.publication_id,'source_digest',h.source_digest,
    'revision',h.revision,'payload',r.payload,'saved_at',r.saved_at,
    'history',(select jsonb_agg(jsonb_build_object('revision',v.revision,'saved_at',v.saved_at) order by v.revision desc)
       from tct_newsroom_private.draft_revisions v where v.slug=h.slug),
    'approved_digest',(select a.digest from tct_newsroom_private.reviewed_approvals a
       where a.slug=h.slug and a.revision=h.revision)) into result
  from tct_newsroom_private.draft_heads h join tct_newsroom_private.draft_revisions r
    on r.slug=h.slug and r.revision=h.revision where h.slug=p_slug;
  return coalesce(result,'null'::jsonb);
end;
$$;

create function public.tct_newsroom_draft_save(p_key text,p_generation text,p_slug text,p_publication_id text,
 p_source_digest text,p_expected_revision bigint,p_payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare h tct_newsroom_private.draft_heads%rowtype; stamp timestamptz; next_revision bigint; k text;
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['editor','publisher']);
  if p_slug is null or p_slug !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,250}$' or p_publication_id is null
     or length(p_publication_id) not between 1 and 512 or p_source_digest is null
     or p_source_digest !~ '^[0-9a-f]{64}$' or p_expected_revision is null or p_expected_revision not between 0 and 499
     or jsonb_typeof(p_payload) is distinct from 'object' or octet_length(p_payload::text)>524288
     or not(p_payload ?& array['headline','teaser','body','image_url','body_html','carousel_json'])
     or exists(select 1 from jsonb_object_keys(p_payload) x(key) where x.key not in ('headline','teaser','body','image_url','body_html','carousel_json'))
     then raise exception 'invalid draft envelope' using errcode='22023'; end if;
  foreach k in array array['headline','teaser','body','image_url'] loop
    if jsonb_typeof(p_payload->k) is distinct from 'string' then raise exception 'invalid draft field' using errcode='22023'; end if;
  end loop;
  if jsonb_typeof(p_payload->'body_html') not in ('string','null') or
     jsonb_typeof(p_payload->'carousel_json') not in ('string','null') or
     length(p_payload->>'headline') not between 1 and 350 or length(p_payload->>'teaser')>2000 or
     length(p_payload->>'image_url')>4096 or length(p_payload->>'body')<1 or
     position('tct-media:' in p_payload::text)>0 or position('https://newsroom-staging.invalid' in p_payload::text)>0
     then raise exception 'invalid draft fields or unshared media' using errcode='22023'; end if;
  -- Serialize first inserts too. No draft row is overwritten, including on stale save.
  perform pg_advisory_xact_lock(hashtextextended('tct-newsroom-draft:'||p_slug,15));
  select * into h from tct_newsroom_private.draft_heads d where d.slug=p_slug for update;
  if found then
    if h.revision<>p_expected_revision or h.source_digest<>p_source_digest or h.publication_id<>p_publication_id
      then raise exception 'stale draft or published source' using errcode='40001'; end if;
  else
    if p_expected_revision<>0 then raise exception 'stale draft revision' using errcode='40001'; end if;
    -- A single route owns the canonical publication ID.
    insert into tct_newsroom_private.draft_heads values(p_slug,p_publication_id,p_source_digest,1);
  end if;
  next_revision:=p_expected_revision+1;
  insert into tct_newsroom_private.draft_revisions(slug,revision,source_digest,generation,payload,actor)
    values(p_slug,next_revision,p_source_digest,p_generation,p_payload,auth.uid()) returning saved_at into stamp;
  update tct_newsroom_private.draft_heads d set revision=next_revision where d.slug=p_slug;
  return jsonb_build_object('revision',next_revision,'source_digest',p_source_digest,'saved_at',stamp);
end;
$$;

-- Remove the old directly callable Phase 14 approval entry point. Owner-only
-- invocation below is exercised with the *individual authenticated publisher*.
revoke all on function public.tct_newsroom_append(text,text,text) from public,anon,authenticated,service_role;
create function public.tct_newsroom_reviewed_append(p_key text,p_generation text,p_expected_head text,
 p_event_json text,p_digest text,p_slug text,p_revision bigint,p_source_digest text,p_stage_digest text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare h tct_newsroom_private.draft_heads%rowtype; e jsonb; result jsonb;
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['publisher']);
  if p_event_json is null or octet_length(p_event_json)>524288 or p_stage_digest is null or p_stage_digest !~ '^[0-9a-f]{64}$'
    then raise exception 'invalid reviewed event' using errcode='22023'; end if;
  e:=p_event_json::jsonb;
  if e->>'kind' is distinct from 'approve' or e->>'slug' is distinct from p_slug or
     e->'saved_revision' is distinct from to_jsonb(p_revision) or e->>'source_digest' is distinct from p_source_digest
     or e->>'stage_digest' is distinct from p_stage_digest then
    raise exception 'event does not match reviewed draft' using errcode='22023'; end if;
  select * into h from tct_newsroom_private.draft_heads d where d.slug=p_slug for update;
  if not found or h.revision is distinct from p_revision or h.source_digest is distinct from p_source_digest
     or h.publication_id is distinct from e->>'publication_id' then
    raise exception 'reviewed draft changed' using errcode='40001'; end if;
  -- Under the same transaction this prevents a new save between validation and commit.
  result:=public.tct_newsroom_append(p_expected_head,p_event_json,p_digest);
  insert into tct_newsroom_private.reviewed_approvals(digest,slug,revision,generation,stage_digest)
    values(p_digest,p_slug,p_revision,p_generation,p_stage_digest) on conflict(digest) do nothing;
  return result;
end;
$$;

-- Explicit protection release remains possible only through a trusted server
-- with publisher credentials. It does not revert article bytes or publish.
create function public.tct_newsroom_reviewed_release(p_key text,p_generation text,p_expected_head text,p_event_json text,p_digest text)
returns jsonb language plpgsql security definer set search_path='' as $$
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['publisher']);
  if p_event_json is null or octet_length(p_event_json)>524288 or (p_event_json::jsonb)->>'kind' is distinct from 'release'
    then raise exception 'invalid release' using errcode='22023'; end if;
  return public.tct_newsroom_append(p_expected_head,p_event_json,p_digest);
end;
$$;

revoke all on function public.tct_newsroom_editor_access(text,text),
 public.tct_newsroom_draft_index(text,text),public.tct_newsroom_draft_read(text,text,text),
 public.tct_newsroom_draft_save(text,text,text,text,text,bigint,jsonb),
 public.tct_newsroom_reviewed_append(text,text,text,text,text,text,bigint,text,text),
 public.tct_newsroom_reviewed_release(text,text,text,text,text) from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_editor_access(text,text),
 public.tct_newsroom_draft_index(text,text),public.tct_newsroom_draft_read(text,text,text),
 public.tct_newsroom_draft_save(text,text,text,text,text,bigint,jsonb),
 public.tct_newsroom_reviewed_append(text,text,text,text,text,text,bigint,text,text),
 public.tct_newsroom_reviewed_release(text,text,text,text,text) to authenticated;
commit;
