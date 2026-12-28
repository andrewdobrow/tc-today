-- Phase 16. Isolated, disabled; create the private bucket via Storage administration
-- and provision a *separate* machine Auth identity deliberately after review.
begin;
create table tct_newsroom_private.media_backend (
  singleton boolean primary key default true check(singleton),
  user_id uuid not null references auth.users(id),
  enabled boolean not null default false,
  max_bytes bigint not null default 536870912 check(max_bytes between 1 and 1073741824)
);
create table tct_newsroom_private.media_assets (
  digest text primary key check(digest ~ '^[0-9a-f]{64}$'),
  filename text not null check(length(filename) between 1 and 160),
  mime text not null check(mime in ('image/jpeg','image/png','image/webp')),
  width integer not null check(width between 1 and 10000),
  height integer not null check(height between 1 and 10000),
  size bigint not null check(size between 1 and 16777216),
  preview_digest text not null check(preview_digest ~ '^[0-9a-f]{64}$'),
  preview_size bigint not null check(preview_size between 1 and 2097152),
  original_key text not null unique,
  preview_key text not null unique,
  ready boolean not null default false,
  actor uuid not null,
  created_at timestamptz not null default now(),
  ready_at timestamptz,
  check(width::bigint*height<=40000000)
);
alter table tct_newsroom_private.media_backend enable row level security;
alter table tct_newsroom_private.media_assets enable row level security;
revoke all on all tables in schema tct_newsroom_private from public,anon,authenticated,service_role;

-- Storage RLS sees the dedicated machine's signed Auth JWT. No service-role
-- key on the application server, no operator-token access to private blobs.
create function public.tct_newsroom_media_machine() returns boolean
language sql stable security definer set search_path='' as $$
  select exists(select 1 from tct_newsroom_private.media_backend b
   where b.enabled and b.user_id=auth.uid() and not exists(
     select 1 from tct_newsroom_private.operators o where o.user_id=b.user_id and o.enabled)
   and exists(select 1 from storage.buckets x where x.id='tct-newsroom-private' and x.public is false))
$$;
revoke all on function public.tct_newsroom_media_machine() from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_media_machine() to anon,authenticated;

-- A disabled machine identity still must not inherit ordinary bucket grants.
create function public.tct_newsroom_media_identity() returns boolean
language sql stable security definer set search_path='' as $$
  select exists(select 1 from tct_newsroom_private.media_backend b where b.user_id=auth.uid())
$$;
revoke all on function public.tct_newsroom_media_identity() from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_media_identity() to anon,authenticated;

-- Restrictive guards also protect against a pre-existing permissive Storage
-- policy. The machine cannot use such policies to access other buckets.
-- Administrators/service-role retain their inherent privileged access.
create policy tct_newsroom_media_read_guard on storage.objects as restrictive
for select to anon,authenticated using (
  (bucket_id='tct-newsroom-private' and (select public.tct_newsroom_media_machine()))
  or (bucket_id<>'tct-newsroom-private' and not (select public.tct_newsroom_media_identity()))
);
create policy tct_newsroom_media_insert_guard on storage.objects as restrictive
for insert to anon,authenticated with check (
  (bucket_id='tct-newsroom-private' and (select public.tct_newsroom_media_machine()))
  or (bucket_id<>'tct-newsroom-private' and not (select public.tct_newsroom_media_identity()))
);
create policy tct_newsroom_media_update_guard on storage.objects as restrictive
for update to anon,authenticated using (bucket_id<>'tct-newsroom-private' and not (select public.tct_newsroom_media_identity()))
with check(bucket_id<>'tct-newsroom-private' and not (select public.tct_newsroom_media_identity()));
create policy tct_newsroom_media_delete_guard on storage.objects as restrictive
for delete to anon,authenticated using (bucket_id<>'tct-newsroom-private' and not (select public.tct_newsroom_media_identity()));

-- Even the machine can only address keys reserved by a validated server.
create function public.tct_newsroom_media_reserved(p_name text) returns boolean
language sql stable security definer set search_path='' as $$
 select public.tct_newsroom_media_machine() and exists(
   select 1 from tct_newsroom_private.media_assets a where a.original_key=p_name or a.preview_key=p_name)
$$;
revoke all on function public.tct_newsroom_media_reserved(text) from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_media_reserved(text) to authenticated;
create policy tct_newsroom_media_machine_read on storage.objects
for select to authenticated using(bucket_id='tct-newsroom-private' and public.tct_newsroom_media_reserved(name));
create policy tct_newsroom_media_machine_insert on storage.objects
for insert to authenticated with check(bucket_id='tct-newsroom-private' and public.tct_newsroom_media_reserved(name));
-- A second restrictive reserved-key guard closes even permissive blanket
-- grants within the private bucket.
create policy tct_newsroom_media_reserved_read_guard on storage.objects as restrictive
for select to authenticated using(bucket_id<>'tct-newsroom-private' or public.tct_newsroom_media_reserved(name));
create policy tct_newsroom_media_reserved_insert_guard on storage.objects as restrictive
for insert to authenticated with check(bucket_id<>'tct-newsroom-private' or public.tct_newsroom_media_reserved(name));

create function tct_newsroom_private.media_permission(p_key text,p_generation text,p_roles text[])
returns bigint language plpgsql security definer set search_path='' as $$
declare quota bigint;
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,p_roles);
  select b.max_bytes into quota from tct_newsroom_private.media_backend b where b.singleton and b.enabled
    and not exists(select 1 from tct_newsroom_private.operators o where o.user_id=b.user_id and o.enabled);
  if not found or not exists(select 1 from storage.buckets x where x.id='tct-newsroom-private' and x.public is false)
    then raise exception 'private media not configured' using errcode='42501'; end if;
  return quota;
end;
$$;
revoke all on function tct_newsroom_private.media_permission(text,text,text[]) from public,anon,authenticated,service_role;

create function public.tct_newsroom_media_access(p_key text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare quota bigint;
begin
  quota:=tct_newsroom_private.media_permission(p_key,p_generation,array['reader','editor','publisher']);
  return jsonb_build_object('enabled',true,'max_bytes',quota);
end;
$$;
create function public.tct_newsroom_media_reserve(p_key text,p_generation text,p_digest text,p_filename text,
 p_mime text,p_width integer,p_height integer,p_size bigint,p_preview_digest text,p_preview_size bigint)
returns jsonb language plpgsql security definer set search_path='' as $$
declare a tct_newsroom_private.media_assets%rowtype; quota bigint; ext text;
begin
  perform tct_newsroom_private.media_permission(p_key,p_generation,array['editor','publisher']);
  -- Serialize reservations and count pending bytes as well as ready bytes.
  select b.max_bytes into quota from tct_newsroom_private.media_backend b where b.singleton and b.enabled for update;
  if not found then raise exception 'private media disabled' using errcode='42501'; end if;
  ext:=case p_mime when 'image/jpeg' then 'jpg' when 'image/png' then 'png' when 'image/webp' then 'webp' else null end;
  if p_digest is null or p_digest !~ '^[0-9a-f]{64}$' or p_preview_digest is null or p_preview_digest !~ '^[0-9a-f]{64}$'
     or p_filename is null or length(p_filename) not between 1 and 160 or ext is null
     or p_width is null or p_width not between 1 and 10000 or p_height is null or p_height not between 1 and 10000
     or p_width::bigint*p_height>40000000 or p_size is null or p_size not between 1 and 16777216
     or p_preview_size is null or p_preview_size not between 1 and 2097152 then
    raise exception 'invalid media identity' using errcode='22023';
  end if;
  select * into a from tct_newsroom_private.media_assets where digest=p_digest;
  if found then
    if a.mime<>p_mime or a.width<>p_width or a.height<>p_height or a.size<>p_size then
      raise exception 'immutable original identity mismatch' using errcode='22023'; end if;
    -- Existing previews may have been encoded by a previous Pillow version.
    -- A pending asset must retain its original reservation; never overwrite.
    if not a.ready and (a.preview_digest<>p_preview_digest or a.preview_size<>p_preview_size) then
      raise exception 'pending immutable preview differs' using errcode='22023'; end if;
    return to_jsonb(a)-'actor';
  end if;
  if (select coalesce(sum(size+preview_size),0) from tct_newsroom_private.media_assets)+p_size+p_preview_size>quota
     or (select count(*) from tct_newsroom_private.media_assets)>=5000 then
    raise exception 'private media capacity reached' using errcode='54000'; end if;
  insert into tct_newsroom_private.media_assets(digest,filename,mime,width,height,size,preview_digest,preview_size,original_key,preview_key,actor)
    values(p_digest,p_filename,p_mime,p_width,p_height,p_size,p_preview_digest,p_preview_size,
           'original/'||left(p_digest,2)||'/'||p_digest||'.'||ext,
           'preview/'||left(p_digest,2)||'/'||p_digest||'/'||p_preview_digest||'.webp',auth.uid())
    returning * into a;
  return to_jsonb(a)-'actor';
end;
$$;

create function public.tct_newsroom_media_finalize(p_key text,p_generation text,p_digest text,p_preview_digest text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare a tct_newsroom_private.media_assets%rowtype;
begin
  perform tct_newsroom_private.media_permission(p_key,p_generation,array['editor','publisher']);
  select * into a from tct_newsroom_private.media_assets where digest=p_digest for update;
  if not found or a.preview_digest is distinct from p_preview_digest then
    raise exception 'media reservation missing or changed' using errcode='22023'; end if;
  if not exists(select 1 from storage.objects o where o.bucket_id='tct-newsroom-private' and o.name=a.original_key
       and o.metadata->>'size'=a.size::text)
     or not exists(select 1 from storage.objects o where o.bucket_id='tct-newsroom-private' and o.name=a.preview_key
       and o.metadata->>'size'=a.preview_size::text) then
    raise exception 'reserved objects not verified present' using errcode='22023'; end if;
  update tct_newsroom_private.media_assets set ready=true,ready_at=coalesce(ready_at,now()) where digest=p_digest returning * into a;
  return to_jsonb(a)-'actor';
end;
$$;
create function public.tct_newsroom_media_read(p_key text,p_generation text,p_digest text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare a tct_newsroom_private.media_assets%rowtype;
begin
  perform tct_newsroom_private.media_permission(p_key,p_generation,array['reader','editor','publisher']);
  select * into a from tct_newsroom_private.media_assets where digest=p_digest and ready;
  if not found then return 'null'::jsonb; end if;
  return to_jsonb(a)-'actor';
end;
$$;
create function public.tct_newsroom_media_list(p_key text,p_generation text,p_query text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
  perform tct_newsroom_private.media_permission(p_key,p_generation,array['reader','editor','publisher']);
  select coalesce(jsonb_agg(to_jsonb(a)-'actor' order by a.created_at desc,a.digest),'[]'::jsonb) into result
   from (select * from tct_newsroom_private.media_assets where ready and position(lower(left(coalesce(p_query,''),200)) in lower(filename))>0
    order by created_at desc,digest limit 100) a;
  return result;
end;
$$;
revoke all on function public.tct_newsroom_media_access(text,text),
 public.tct_newsroom_media_reserve(text,text,text,text,text,integer,integer,bigint,text,bigint),
 public.tct_newsroom_media_finalize(text,text,text,text),
 public.tct_newsroom_media_read(text,text,text),public.tct_newsroom_media_list(text,text,text) from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_media_access(text,text),
 public.tct_newsroom_media_reserve(text,text,text,text,text,integer,integer,bigint,text,bigint),
 public.tct_newsroom_media_finalize(text,text,text,text),
 public.tct_newsroom_media_read(text,text,text),public.tct_newsroom_media_list(text,text,text) to authenticated;

create function tct_newsroom_private.validate_draft_media(p_payload jsonb)
returns void language plpgsql security definer set search_path='' as $$
declare photos jsonb; item jsonb; ref text; refs text[];
begin
  refs:=array[p_payload->>'image_url'];
  if p_payload->>'carousel_json' is not null then
    photos:=(p_payload->>'carousel_json')::jsonb;
    if jsonb_typeof(photos) is distinct from 'array' or jsonb_array_length(photos)>30 then
      raise exception 'invalid carousel' using errcode='22023'; end if;
    for item in select value from jsonb_array_elements(photos) loop
      if jsonb_typeof(item) is distinct from 'object' or jsonb_typeof(item->'url') is distinct from 'string' then
        raise exception 'invalid carousel reference' using errcode='22023'; end if;
      refs:=array_append(refs,item->>'url');
    end loop;
  end if;
  foreach ref in array refs loop
    if left(ref,10)='tct-media:' then
      if ref !~ '^tct-media:sha256:[0-9a-f]{64}$' or not exists(
        select 1 from tct_newsroom_private.media_assets a where a.digest=substring(ref from 18) and a.ready)
        then raise exception 'unverified shared image reference' using errcode='22023'; end if;
    end if;
  end loop;
end;
$$;
revoke all on function tct_newsroom_private.validate_draft_media(jsonb) from public,anon,authenticated,service_role;

-- The Phase 15 CAS is retained verbatim except the ready-asset check.
create or replace function public.tct_newsroom_draft_save(p_key text,p_generation text,p_slug text,p_publication_id text,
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
     position('tct-media:' in (p_payload-array['image_url','carousel_json'])::text)>0 or position('https://newsroom-staging.invalid' in p_payload::text)>0
     then raise exception 'invalid draft fields or unshared media' using errcode='22023'; end if;
  perform tct_newsroom_private.validate_draft_media(p_payload);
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

-- Preserve the browser-reviewed PRIVATE manifest separately from the
-- final verified Bunny delivery package digest in the authority event.
alter table tct_newsroom_private.reviewed_approvals add column source_stage_digest text;
update tct_newsroom_private.reviewed_approvals set source_stage_digest=stage_digest;
alter table tct_newsroom_private.reviewed_approvals alter column source_stage_digest set not null;
alter table tct_newsroom_private.reviewed_approvals add constraint reviewed_source_stage_digest check(source_stage_digest ~ '^[0-9a-f]{64}$');
alter table tct_newsroom_private.reviewed_approvals add column delivery_mode text not null default 'none'
 check(delivery_mode in ('none','bunny_verified'));
revoke all on function public.tct_newsroom_reviewed_append(text,text,text,text,text,text,bigint,text,text) from public,anon,authenticated,service_role;
create function public.tct_newsroom_reviewed_append_v2(p_key text,p_generation text,p_expected_head text,
 p_event_json text,p_digest text,p_slug text,p_revision bigint,p_source_digest text,p_stage_digest text,
 p_source_stage_digest text,p_delivery_mode text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb; e jsonb; prior tct_newsroom_private.reviewed_approvals%rowtype; payload jsonb; ref text; refs text[];
begin
  perform tct_newsroom_private.editor_permission(p_key,p_generation,array['publisher']);
  if p_source_stage_digest is null or p_source_stage_digest !~ '^[0-9a-f]{64}$' or
     p_delivery_mode is null or p_delivery_mode not in ('none','bunny_verified') or
     p_event_json is null or octet_length(p_event_json)>524288 or p_stage_digest is null or p_stage_digest !~ '^[0-9a-f]{64}$' then
    raise exception 'invalid review delivery binding' using errcode='22023'; end if;
  e:=p_event_json::jsonb;
  if p_delivery_mode='none' and p_source_stage_digest<>p_stage_digest then
    raise exception 'undelivered review digest mismatch' using errcode='22023'; end if;
  if p_delivery_mode='bunny_verified' and (p_source_stage_digest=p_stage_digest or
     jsonb_typeof(e->'receipts') is distinct from 'array' or jsonb_array_length(e->'receipts')=0
     or exists(select 1 from jsonb_array_elements(e->'receipts') r(value) where r.value->>'mode' is distinct from 'bunny_verified')) then
    raise exception 'missing verified delivery receipt' using errcode='22023'; end if;
  -- Old reviewed append function performs publisher, exact draft and ledger
  -- CAS atomically, now only callable by the database owner.
  result:=public.tct_newsroom_reviewed_append(p_key,p_generation,p_expected_head,p_event_json,p_digest,
              p_slug,p_revision,p_source_digest,p_stage_digest);
  select d.payload into strict payload from tct_newsroom_private.draft_revisions d where d.slug=p_slug and d.revision=p_revision;
  refs:=array[payload->>'image_url'];
  if payload->>'carousel_json' is not null then
    refs:=refs||array(select x.value->>'url' from jsonb_array_elements((payload->>'carousel_json')::jsonb) x(value));
  end if;
  foreach ref in array refs loop
    if left(ref,10)='tct-media:' and (p_delivery_mode<>'bunny_verified' or not exists(
        select 1 from jsonb_array_elements(e->'receipts') r(value)
         where r.value->>'digest'=substring(ref from 18) and r.value->>'mode'='bunny_verified')) then
      raise exception 'reviewed shared image lacks verified delivery receipt' using errcode='22023';
    end if;
  end loop;
  select * into prior from tct_newsroom_private.reviewed_approvals where digest=p_digest;
  if result->>'status'='already_committed' then
    if prior.source_stage_digest is distinct from p_source_stage_digest or prior.delivery_mode is distinct from p_delivery_mode then
      raise exception 'review delivery retry mismatch' using errcode='22023'; end if;
  else
    update tct_newsroom_private.reviewed_approvals set source_stage_digest=p_source_stage_digest,delivery_mode=p_delivery_mode where digest=p_digest;
  end if;
  return result;
end;
$$;
-- Phase 15 insert statement needs a source digest default for the newly
-- introduced column; fill exactly the event stage digest via a small trigger.
create function tct_newsroom_private.review_source_default() returns trigger
language plpgsql set search_path='' as $$
begin
 if new.source_stage_digest is null then new.source_stage_digest:=new.stage_digest; end if;
 return new;
end;
$$;
revoke all on function tct_newsroom_private.review_source_default() from public,anon,authenticated,service_role;
create trigger review_source_default before insert on tct_newsroom_private.reviewed_approvals
for each row execute function tct_newsroom_private.review_source_default();
revoke all on function public.tct_newsroom_reviewed_append_v2(text,text,text,text,text,text,bigint,text,text,text,text) from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_reviewed_append_v2(text,text,text,text,text,text,bigint,text,text,text,text) to authenticated;
commit;
