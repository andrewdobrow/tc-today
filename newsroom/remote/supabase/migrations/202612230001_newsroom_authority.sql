-- Intentionally isolated from the membership deployment. Apply only after review.
begin;
create schema tct_newsroom_private;
revoke all on schema tct_newsroom_private from public, anon, authenticated, service_role;

create table tct_newsroom_private.operators (
  user_id uuid primary key references auth.users(id) on delete cascade,
  role text not null check (role in ('reader','publisher')),
  enabled boolean not null default false
);
create table tct_newsroom_private.head (
  singleton boolean primary key default true check (singleton),
  sequence bigint not null check (sequence >= 0),
  digest text not null check (digest ~ '^[0-9a-f]{64}$'),
  bytes bigint not null check (bytes >= 0)
);
insert into tct_newsroom_private.head values (true,0,repeat('0',64),0);
create table tct_newsroom_private.events (
  sequence bigint primary key,
  digest text not null unique,
  event_json text not null,
  stage_digest text unique,
  actor uuid not null,
  received_at timestamptz not null default now()
);
create table tct_newsroom_private.active (
  publication_id text primary key,
  slug text not null unique,
  digest text not null references tct_newsroom_private.events(digest),
  approval jsonb not null
);
alter table tct_newsroom_private.operators enable row level security;
alter table tct_newsroom_private.head enable row level security;
alter table tct_newsroom_private.events enable row level security;
alter table tct_newsroom_private.active enable row level security;
revoke all on all tables in schema tct_newsroom_private from public, anon, authenticated, service_role;

-- One statement, one MVCC snapshot across head and entire chain.
create function tct_newsroom_private.snapshot() returns jsonb
language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('version',1,'head',h.digest,'sequence',h.sequence,
    'events',coalesce((select jsonb_agg(jsonb_build_object('seq',e.sequence,
    'event_json',e.event_json,'digest',e.digest) order by e.sequence)
    from tct_newsroom_private.events e),'[]'::jsonb))
  from tct_newsroom_private.head h where singleton
$$;
revoke all on function tct_newsroom_private.snapshot() from public, anon, authenticated, service_role;

create function public.tct_newsroom_snapshot() returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
  if not exists(select 1 from tct_newsroom_private.operators
    where user_id=auth.uid() and enabled and role in ('reader','publisher')) then
    raise exception 'newsroom access denied' using errcode='42501';
  end if;
  return tct_newsroom_private.snapshot();
end;
$$;
revoke all on function public.tct_newsroom_snapshot() from public, anon, authenticated, service_role;
grant execute on function public.tct_newsroom_snapshot() to authenticated;

create function public.tct_newsroom_engine_snapshot() returns jsonb
language sql stable security definer set search_path = '' as $$
  select tct_newsroom_private.snapshot()
$$;
revoke all on function public.tct_newsroom_engine_snapshot() from public, anon, authenticated, service_role;
grant execute on function public.tct_newsroom_engine_snapshot() to service_role;

create function public.tct_newsroom_append(p_expected_head text,p_event_json text,p_digest text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  h tct_newsroom_private.head%rowtype;
  prior tct_newsroom_private.active%rowtype;
  committed tct_newsroom_private.events%rowtype;
  e jsonb; l jsonb; r jsonb; v jsonb; k text; sd text; kind text; pub text; slug text; mime_ext text; asset_key text;
begin
  -- Lock the operator row too: disabling a publisher serializes with their writes.
  perform 1 from tct_newsroom_private.operators o where o.user_id=uid and o.enabled and o.role='publisher' for share;
  if not found then raise exception 'newsroom publisher required' using errcode='42501'; end if;
  if p_expected_head is null or p_expected_head !~ '^[0-9a-f]{64}$' or
     p_digest is null or p_digest !~ '^[0-9a-f]{64}$' or
     p_event_json is null or octet_length(p_event_json)>524288 or
     encode(sha256(convert_to(p_event_json,'UTF8')),'hex')<>p_digest then
    raise exception 'invalid event envelope' using errcode='22023';
  end if;
  e:=p_event_json::jsonb;
  if jsonb_typeof(e) is distinct from 'object' or e->>'previous' is distinct from p_expected_head
     or e->'version' is distinct from '1'::jsonb or not(e ? 'prior_approval')
     or position('https://newsroom-staging.invalid' in p_event_json)>0 then
    raise exception 'invalid event envelope' using errcode='22023';
  end if;
  select * into strict h from tct_newsroom_private.head where singleton for update;
  select * into committed from tct_newsroom_private.events where digest=p_digest;
  if found then
    if committed.actor<>uid or committed.event_json<>p_event_json then
      raise exception 'event already committed by another operator' using errcode='42501';
    end if;
    return jsonb_build_object('status','already_committed','digest',committed.digest,'sequence',committed.sequence,'head',h.digest);
  end if;
  if h.digest<>p_expected_head then raise exception 'stale newsroom head' using errcode='40001'; end if;
  if h.sequence>=5000 or h.bytes+octet_length(p_event_json)>8388608 then
    raise exception 'newsroom snapshot capacity reached' using errcode='54000';
  end if;
  if e->'sequence' is distinct from to_jsonb(h.sequence+1) or
     jsonb_typeof(e->'publication_id') is distinct from 'string' or
     jsonb_typeof(e->'slug') is distinct from 'string' or
     jsonb_typeof(e->'approved_at') is distinct from 'string' then
    raise exception 'invalid event identity' using errcode='22023';
  end if;
  kind:=e->>'kind'; pub:=e->>'publication_id'; slug:=e->>'slug';
  if length(pub) not between 1 and 512 or slug !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,250}$'
     or kind is null or kind not in ('approve','release') then
    raise exception 'invalid event identity' using errcode='22023';
  end if;
  select * into prior from tct_newsroom_private.active a where a.publication_id=pub;
  if e->'prior_approval' is distinct from coalesce(to_jsonb(prior.digest),'null'::jsonb) or
    (prior.digest is not null and prior.slug<>slug) then
    raise exception 'invalid approval ancestry' using errcode='22023';
  end if;
  if kind='approve' then
    sd:=e->>'stage_digest';
    if sd is null or sd !~ '^[0-9a-f]{64}$' or coalesce(e->>'source_digest','') !~ '^[0-9a-f]{64}$'
       or jsonb_typeof(e->'saved_revision') is distinct from 'number'
       or coalesce(e->>'saved_revision','') !~ '^[1-9][0-9]*$'
       or jsonb_typeof(e->'anchor') is distinct from 'object'
       or e->'anchor'->>'canonical_slug' is distinct from slug
       or e->'anchor'->>'publication_id' is distinct from pub
       or e->'anchor'->>'canonical_publication_id' is distinct from pub
       or jsonb_typeof(e->'locks') is distinct from 'object' or e->'locks'='{}'::jsonb
       or jsonb_typeof(e->'receipts') is distinct from 'array'
       or jsonb_typeof(e->'image_aliases') is distinct from 'array'
       or not(e ? 'lead_url') then
      raise exception 'invalid approval shape' using errcode='22023';
    end if;
    if prior.digest is not null and prior.approval->'anchor' is distinct from e->'anchor' then
      raise exception 'material anchor changed' using errcode='22023';
    end if;
    for k,l in select key,value from jsonb_each(e->'locks') loop
      if k not in ('headline','teaser','body_html','featured','feature_meta','feature_schema','hero_html','carousel_images')
         or jsonb_typeof(l) is distinct from 'object' or not(l ? 'desired')
         or jsonb_typeof(l->'accepted') is distinct from 'array' then
        raise exception 'invalid editorial lock' using errcode='22023';
      end if;
      if not exists(select 1 from jsonb_array_elements(l->'accepted') x(value) where x.value=l->'desired') then
        raise exception 'desired value not accepted' using errcode='22023';
      end if;
    end loop;
    if prior.digest is not null then
      for k,l in select key,value from jsonb_each(prior.approval->'locks') loop
        if not(e->'locks' ? k) then raise exception 'prior editorial lock removed' using errcode='22023'; end if;
        for v in select value from jsonb_array_elements(l->'accepted') loop
          if not exists(select 1 from jsonb_array_elements(e->'locks'->k->'accepted') x(value) where x.value=v) then
            raise exception 'prior accepted value removed' using errcode='22023';
          end if;
        end loop;
      end loop;
    end if;
    for r in select value from jsonb_array_elements(e->'receipts') loop
      mime_ext:=case r->>'mime' when 'image/jpeg' then 'jpg' when 'image/png' then 'png' when 'image/webp' then 'webp' else null end;
      asset_key:='articles/'||left(r->>'digest',2)||'/'||(r->>'digest')||'.'||mime_ext;
      if r->>'mode' is distinct from 'bunny_verified' or r->>'provider' is distinct from 'bunny'
         or coalesce(r->>'digest','') !~ '^[0-9a-f]{64}$' or mime_ext is null
         or r->>'origin_sha256' is distinct from r->>'digest'
         or r->>'cdn_sha256' is distinct from r->>'digest'
         or r->>'storage_key' is distinct from asset_key
         or r->>'public_url' is distinct from 'https://images.treasurecoast.today/'||asset_key then
        raise exception 'invalid verified media receipt' using errcode='22023';
      end if;
    end loop;
    if prior.digest is not null then
      for r in select value from jsonb_array_elements(prior.approval->'receipts') loop
        if not exists(select 1 from jsonb_array_elements(e->'receipts') x(value)
          where x.value->>'digest'=r->>'digest' and x.value->>'public_url'=r->>'public_url') then
          raise exception 'prior media receipt removed' using errcode='22023';
        end if;
      end loop;
    end if;
  elsif prior.digest is null or e ?| array['locks','receipts','stage_digest','anchor'] then
    raise exception 'invalid release' using errcode='22023';
  end if;
  insert into tct_newsroom_private.events(sequence,digest,event_json,stage_digest,actor)
    values(h.sequence+1,p_digest,p_event_json,sd,uid);
  if kind='approve' then
    insert into tct_newsroom_private.active(publication_id,slug,digest,approval) values(pub,slug,p_digest,e)
      on conflict(publication_id) do update set digest=excluded.digest,approval=excluded.approval;
  else
    delete from tct_newsroom_private.active a where a.publication_id=pub;
  end if;
  update tct_newsroom_private.head set sequence=h.sequence+1,digest=p_digest,bytes=h.bytes+octet_length(p_event_json) where singleton;
  return jsonb_build_object('status','committed','digest',p_digest,'sequence',h.sequence+1,'head',p_digest);
end;
$$;
revoke all on function public.tct_newsroom_append(text,text,text) from public, anon, authenticated, service_role;
grant execute on function public.tct_newsroom_append(text,text,text) to authenticated;
commit;
