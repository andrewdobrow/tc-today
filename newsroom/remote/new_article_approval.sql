-- Private STAGING ONLY. Do not add to production migrations.
-- Existing tool's staging backend generation/key hash guard is deliberately
-- exact for installation. The RPC subsequently checks the current generation.
do $guard$
begin
    if not exists (select 1 from tct_newsroom_private.editor_backend
        where singleton and enabled and generation='1fcf96e0cc8e020a46b5a2b218b10713bd6ad48a'
        and key_sha256='ae55b18e78c088630ea203f321ced892a2dbe6d9698e754957955301b6a32f32')
        or exists(select 1 from tct_newsroom_private.source_backend)
        or exists(select 1 from tct_newsroom_private.publication_runs where finished_at is null)
    then raise exception 'Expected idle isolated newsroom staging generation'; end if;
end
$guard$;

create table tct_newsroom_private.new_article_reservations (
    id uuid primary key,
    revision bigint not null,
    slug text not null unique,
    publication_id text not null unique,
    digest text not null unique references tct_newsroom_private.events(digest),
    generation text not null check (generation ~ '^[0-9a-f]{40}$'),
    approved_at timestamptz not null,
    foreign key(id,revision) references tct_newsroom_private.new_article_revisions(id,revision)
);
alter table tct_newsroom_private.new_article_reservations enable row level security;
revoke all on tct_newsroom_private.new_article_reservations from public,anon,authenticated;

-- Match the Python canonical_json contract for the bounded event schema
-- (strings, integer numbers, arrays, booleans, null, objects). JSONB's default
-- textual ordering is not the authority hash.
create function tct_newsroom_private.creation_canonical(v jsonb)
returns text language plpgsql immutable strict set search_path='' as $$
declare result text;
begin
    case jsonb_typeof(v)
    when 'object' then
        select '{'||coalesce(string_agg(to_jsonb(key)::text||':'||
            tct_newsroom_private.creation_canonical(value),',' order by key collate pg_catalog."C"),'')||'}'
            into result from jsonb_each(v);
    when 'array' then
        select '['||coalesce(string_agg(tct_newsroom_private.creation_canonical(value),',' order by ord),'')||']'
            into result from jsonb_array_elements(v) with ordinality as x(value,ord);
    else result:=v::text;
    end case;
    return result;
end $$;
revoke all on function tct_newsroom_private.creation_canonical(jsonb) from public,anon,authenticated;

create function tct_newsroom_private.protect_reserved_new_draft()
returns trigger language plpgsql security definer set search_path='' as $$
begin
    -- The same advisory lock is taken by new_draft_save and new_draft_approve.
    perform pg_advisory_xact_lock(155048271,163788221);
    if exists(select 1 from tct_newsroom_private.new_article_reservations where id=new.id)
    then raise exception 'approved first-publication draft is immutable' using errcode='40001'; end if;
    return new;
end $$;
revoke all on function tct_newsroom_private.protect_reserved_new_draft() from public,anon,authenticated;
create trigger tct_new_draft_reserved before insert on tct_newsroom_private.new_article_revisions
for each row execute function tct_newsroom_private.protect_reserved_new_draft();

-- Ordinary editorial append/release may not replace a reserved new story.
create function tct_newsroom_private.protect_created_identity()
returns trigger language plpgsql security definer set search_path='' as $$
declare e jsonb:=new.event_json::jsonb;
begin
    if e->>'kind'<>'create' and exists (
        select 1 from tct_newsroom_private.new_article_reservations r
        join tct_newsroom_private.new_article_revisions d on d.id=r.id and d.revision=r.revision
        where r.slug=e->>'slug' or r.publication_id=e->>'publication_id'
            or lower(d.payload->>'headline')=lower(e->'locks'->'headline'->>'desired'))
    then raise exception 'reserved first-publication identity' using errcode='40001'; end if;
    return new;
end $$;
revoke all on function tct_newsroom_private.protect_created_identity() from public,anon,authenticated;
create trigger tct_protect_new_identity before insert on tct_newsroom_private.events
for each row execute function tct_newsroom_private.protect_created_identity();

create function public.tct_newsroom_new_draft_approve(p_key text,p_generation text,
    p_expected_head text,p_event_json text,p_digest text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
    uid uuid:=auth.uid(); h tct_newsroom_private.head%rowtype;
    prior tct_newsroom_private.events%rowtype;
    saved tct_newsroom_private.new_article_revisions%rowtype;
    e jsonb; d jsonb; originals jsonb; photo jsonb; proof jsonb; original jsonb; r jsonb;
    draft_uuid uuid; v_slug text; v_pub text; sd text; stamp timestamptz;
    img_digest text; mime_ext text; v_original_key text; v_url text;
    used text[]:=array[]::text[]; urls text[]:=array[]::text[]; total bigint:=0; i integer; n integer;
    fields text[]:=array['version','kind','sequence','previous','prior_approval','publication_id',
        'slug','approved_at','draft_id','saved_revision','draft','photos','proofs','receipts',
        'source_digest','stage_digest','source_generation'];
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['publisher']);
    if uid is distinct from '593c488e-099f-4bd9-99c0-7e1ade2dccfa'::uuid
        or exists(select 1 from tct_newsroom_private.source_backend)
        then raise exception 'isolated staging publisher required' using errcode='42501'; end if;
    if coalesce(p_expected_head,'') !~ '^[0-9a-f]{64}$' or coalesce(p_digest,'') !~ '^[0-9a-f]{64}$'
        or p_event_json is null or octet_length(p_event_json)>524288
        or encode(sha256(convert_to(p_event_json,'UTF8')),'hex')<>p_digest
        or position('https://newsroom-staging.invalid' in p_event_json)>0
        then raise exception 'invalid first-publication event envelope' using errcode='22023'; end if;
    e:=p_event_json::jsonb;
    if jsonb_typeof(e) is distinct from 'object' or not(e ?& fields)
        or (select count(*) from jsonb_object_keys(e))<>cardinality(fields)
        or tct_newsroom_private.creation_canonical(e)<>p_event_json
        or e->>'version' is distinct from '1' or jsonb_typeof(e->'version') is distinct from 'number'
        or e->>'kind' is distinct from 'create' or e->>'previous' is distinct from p_expected_head
        or e->'prior_approval' is distinct from 'null'::jsonb
        or e->>'source_generation' is distinct from p_generation
        or coalesce(e->>'draft_id','') !~ '^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$'
        or coalesce(e->>'saved_revision','') !~ '^[1-9][0-9]{0,2}$'
        or jsonb_typeof(e->'saved_revision') is distinct from 'number'
        or jsonb_typeof(e->'approved_at') is distinct from 'string'
        or coalesce(e->>'approved_at','') !~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$'
        or coalesce(e->>'stage_digest','') !~ '^[a-f0-9]{64}$'
        or e->>'stage_digest'<>encode(sha256(convert_to(tct_newsroom_private.creation_canonical(
            e-array['stage_digest','version','kind','sequence','previous','prior_approval']),'UTF8')),'hex')
        then raise exception 'invalid first-publication event shape' using errcode='22023'; end if;

    -- Serialize new-draft revision checks with saves, then use the same head
    -- lock and publication-run fence as ordinary reviewed approvals.
    perform pg_advisory_xact_lock(155048271,163788221);
    select * into strict h from tct_newsroom_private.head where singleton for update;
    select * into prior from tct_newsroom_private.events where digest=p_digest;
    if found then
        if prior.actor<>uid or prior.event_json<>p_event_json
            or not exists(select 1 from tct_newsroom_private.new_article_reservations where digest=p_digest)
            then raise exception 'event already committed by another operator' using errcode='42501'; end if;
        return jsonb_build_object('status','already_committed','digest',prior.digest,'sequence',prior.sequence,'head',h.digest);
    end if;
    if h.digest<>p_expected_head then raise exception 'stale newsroom head' using errcode='40001'; end if;
    if h.sequence>=5000 or h.bytes+octet_length(p_event_json)>8388608
       then raise exception 'newsroom snapshot capacity reached' using errcode='54000'; end if;
    if e->'sequence' is distinct from to_jsonb(h.sequence+1)
       then raise exception 'invalid event sequence' using errcode='22023'; end if;
    draft_uuid:=(e->>'draft_id')::uuid;
    select * into saved from tct_newsroom_private.new_article_revisions
        where id=draft_uuid order by revision desc limit 1;
    if not found or e->'saved_revision' is distinct from to_jsonb(saved.revision)
        or e->'draft' is distinct from saved.payload
        then raise exception 'reviewed new draft changed' using errcode='40001'; end if;
    d:=saved.payload; v_slug:=e->>'slug'; v_pub:=e->>'publication_id'; sd:=e->>'stage_digest';
    stamp:=(e->>'approved_at')::timestamptz;
    if coalesce(v_slug,'') !~ '^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]{0,79}$'
        or right(v_slug,1)='-' or left(v_slug,10) is distinct from d->>'publish_on'
        or v_pub is distinct from 'publication:'||left(encode(sha256(convert_to(v_slug,'UTF8')),'hex'),24)
        or e->>'source_digest' is distinct from encode(sha256(convert_to(tct_newsroom_private.creation_canonical(d),'UTF8')),'hex')
        or d->>'byline' is distinct from 'Andrew Dobrow' or trim(d->>'headline')='' or trim(d->>'teaser')='' or trim(d->>'body')=''
        or (d->>'sponsor_name'='')<>(d->>'sponsor_url'='')
        or stamp<clock_timestamp()-interval '15 minutes' or stamp>clock_timestamp()+interval '1 minute'
        or (stamp at time zone 'America/New_York')::date is distinct from (d->>'publish_on')::date
        or (stamp at time zone 'America/New_York')::date is distinct from (clock_timestamp() at time zone 'America/New_York')::date
        then raise exception 'new draft identity or timestamp mismatch' using errcode='22023'; end if;
    if exists(select 1 from tct_newsroom_private.active a where a.slug=v_slug or a.publication_id=v_pub
        or lower(a.approval->'locks'->'headline'->>'desired')=lower(d->>'headline')
        or lower(a.approval->'draft'->>'headline')=lower(d->>'headline'))
        or exists(select 1 from tct_newsroom_private.new_article_reservations where id=draft_uuid)
        then raise exception 'new article identity already reserved' using errcode='23505'; end if;

    -- Validate the exact photo order, captions, alt and credits against the
    -- saved revision. For private uploads require the registered immutable
    -- receipt. Filesystem-only proofs are independently checked by the
    -- trusted staging renderer both before approval and before release.
    perform tct_newsroom_private.validate_draft_media(d);
    originals:=(d->>'carousel_json')::jsonb;
    if jsonb_typeof(originals) is distinct from 'array'
        or jsonb_typeof(e->'photos') is distinct from 'array'
        or jsonb_typeof(e->'proofs') is distinct from 'array'
        or jsonb_typeof(e->'receipts') is distinct from 'array'
        then raise exception 'invalid new article media inventory' using errcode='22023'; end if;
    n:=jsonb_array_length(originals);
    if n not between 1 and 12 or jsonb_array_length(e->'photos')<>n or jsonb_array_length(e->'proofs')<>n
        or jsonb_array_length(e->'receipts')>n or originals->0->>'url' is distinct from d->>'image_url'
        then raise exception 'invalid new article image count' using errcode='22023'; end if;
    for i in 0..n-1 loop
        original:=originals->i; photo:=e->'photos'->i; proof:=e->'proofs'->i;
        img_digest:=proof->>'digest'; v_url:=proof->>'url';
        if jsonb_typeof(original) is distinct from 'object' or jsonb_typeof(photo) is distinct from 'object'
           or jsonb_typeof(proof) is distinct from 'object'
           or (select count(*) from jsonb_object_keys(proof))<>3
           or not(proof ?& array['digest','url','size'])
           or jsonb_typeof(proof->'size') is distinct from 'number'
           or coalesce(proof->>'size','') !~ '^[1-9][0-9]{0,7}$'
           or (proof->>'size')::bigint>16777216
           or coalesce(img_digest,'') !~ '^[a-f0-9]{64}$'
           or jsonb_typeof(proof->'url') is distinct from 'string'
           or trim(coalesce(original->>'alt',''))=''
           or photo is distinct from (original||jsonb_build_object('url',v_url))
           or v_url=any(urls) then raise exception 'new article image proof mismatch' using errcode='22023'; end if;
        urls:=array_append(urls,v_url);total:=total+(proof->>'size')::bigint;
        if left(original->>'url',10)='tct-media:' then
            if original->>'url' is distinct from 'tct-media:sha256:'||img_digest
                or (select count(*) from jsonb_array_elements(e->'receipts') x(value) where x.value->>'digest'=img_digest)<>1
                then raise exception 'missing private image receipt' using errcode='22023'; end if;
            select value into strict r from jsonb_array_elements(e->'receipts') x(value) where x.value->>'digest'=img_digest;
            mime_ext:=case r->>'mime' when 'image/jpeg' then 'jpg' when 'image/png' then 'png' when 'image/webp' then 'webp' else null end;
            v_original_key:='original/'||left(img_digest,2)||'/'||img_digest||'.'||mime_ext;
            if jsonb_typeof(r) is distinct from 'object' or (select count(*) from jsonb_object_keys(r))<>10
                or not(r ?& array['digest','mime','width','height','size','mode','provider','storage_key','public_url','origin_sha256'])
                or r->>'mode' is distinct from 'staging_verified' or r->>'provider' is distinct from 'supabase_private'
                or mime_ext is null or r->>'origin_sha256' is distinct from img_digest
                or r->>'public_url' is distinct from v_url or r->>'storage_key' is distinct from v_original_key
                or v_url is distinct from 'https://tct-newsroom-staging.anjrued123.workers.dev/images/newsroom-private/'||img_digest||'.'||mime_ext
                or r->'size' is distinct from proof->'size'
                or not exists(select 1 from tct_newsroom_private.media_assets a where a.digest=img_digest and a.ready
                    and a.original_key=v_original_key and a.mime=r->>'mime' and to_jsonb(a.size)=r->'size'
                    and to_jsonb(a.width)=r->'width' and to_jsonb(a.height)=r->'height')
                or not exists(select 1 from tct_newsroom_private.media_backend where singleton and enabled)
                or not exists(select 1 from storage.buckets b join storage.objects o on o.bucket_id=b.id
                    where b.id='tct-newsroom-private' and not b.public and o.name=v_original_key)
                then raise exception 'private image receipt not verified' using errcode='22023'; end if;
            used:=array_append(used,img_digest);
        elsif original->>'url' is distinct from v_url or v_url !~* '^https://treasurecoast\.today/images/([a-z0-9_.-]+/)*[a-z0-9_.-]+\.(webp|jpe?g|png|avif)$'
            or v_url ~ '/\.\.?/' then raise exception 'unapproved first-party photo' using errcode='22023';
        end if;
    end loop;
    if total>134217728 or cardinality(used)<>jsonb_array_length(e->'receipts')
        then raise exception 'unused or oversized new article media receipts' using errcode='22023'; end if;
    insert into tct_newsroom_private.events(sequence,digest,event_json,stage_digest,actor)
        values(h.sequence+1,p_digest,p_event_json,sd,uid);
    insert into tct_newsroom_private.new_article_reservations(id,revision,slug,publication_id,digest,generation,approved_at)
        values(draft_uuid,saved.revision,v_slug,v_pub,p_digest,p_generation,stamp);
    insert into tct_newsroom_private.active(publication_id,slug,digest,approval) values(v_pub,v_slug,p_digest,e);
    update tct_newsroom_private.head set sequence=h.sequence+1,digest=p_digest,bytes=h.bytes+octet_length(p_event_json) where singleton;
    return jsonb_build_object('status','committed','digest',p_digest,'sequence',h.sequence+1,'head',p_digest);
end $$;
revoke all on function public.tct_newsroom_new_draft_approve(text,text,text,text,text) from public,anon,authenticated;
grant execute on function public.tct_newsroom_new_draft_approve(text,text,text,text,text) to authenticated;

create or replace function public.tct_newsroom_new_draft_index(p_key text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
    select coalesce(jsonb_agg(jsonb_build_object('id',d.id,'revision',d.revision,'headline',d.payload->>'headline',
        'category',d.payload->>'category','saved_at',d.saved_at,'approved',
        case when r.id is null then null else jsonb_build_object('revision',r.revision,'slug',r.slug,'digest',r.digest) end)
        order by d.saved_at desc,d.id),'[]'::jsonb) into result
    from (select distinct on (id) id,revision,payload,saved_at
          from tct_newsroom_private.new_article_revisions order by id,revision desc) d
    left join tct_newsroom_private.new_article_reservations r on r.id=d.id;
    return result;
end $$;

create or replace function public.tct_newsroom_new_draft_read(p_key text,p_generation text,p_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
    select jsonb_build_object('id',d.id,'revision',d.revision,'payload',d.payload,'saved_at',d.saved_at,
        'approved',case when r.id is null then null else jsonb_build_object('revision',r.revision,'slug',r.slug,'digest',r.digest) end)
    into result from tct_newsroom_private.new_article_revisions d
        left join tct_newsroom_private.new_article_reservations r on r.id=d.id
        where d.id=p_id order by d.revision desc limit 1;
    return coalesce(result,'null'::jsonb);
end $$;
revoke all on function public.tct_newsroom_new_draft_index(text,text) from public,anon,authenticated;
revoke all on function public.tct_newsroom_new_draft_read(text,text,uuid) from public,anon,authenticated;
grant execute on function public.tct_newsroom_new_draft_index(text,text) to authenticated;
grant execute on function public.tct_newsroom_new_draft_read(text,text,uuid) to authenticated;
