-- Private STAGING ONLY: independent draft identities, no publication authority.
-- Deliberately outside supabase/migrations; do not apply to production.
do $guard$
begin
    if not exists (
        select 1 from tct_newsroom_private.editor_backend
        where singleton and enabled
        and generation='1fcf96e0cc8e020a46b5a2b218b10713bd6ad48a'
        and key_sha256='ae55b18e78c088630ea203f321ced892a2dbe6d9698e754957955301b6a32f32'
    ) then
        raise exception 'Expected isolated staging generation not found';
    end if;
end
$guard$;

create table tct_newsroom_private.new_article_revisions (
    id uuid not null,
    revision bigint not null check (revision between 1 and 500),
    payload jsonb not null check (jsonb_typeof(payload)='object' and octet_length(payload::text)<=360000),
    actor uuid not null,
    generation text not null check (generation ~ '^[0-9a-f]{40}$'),
    saved_at timestamptz not null default now(),
    primary key(id,revision)
);
alter table tct_newsroom_private.new_article_revisions enable row level security;
revoke all on tct_newsroom_private.new_article_revisions from public, anon, authenticated;

create function public.tct_newsroom_new_draft_index(p_key text,p_generation text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
    select coalesce(jsonb_agg(jsonb_build_object('id',d.id,'revision',d.revision,
        'headline',d.payload->>'headline','category',d.payload->>'category','saved_at',d.saved_at)
        order by d.saved_at desc,d.id),'[]'::jsonb) into result
    from (select distinct on (id) id,revision,payload,saved_at
          from tct_newsroom_private.new_article_revisions order by id,revision desc) d;
    return result;
end $$;

create function public.tct_newsroom_new_draft_read(p_key text,p_generation text,p_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['reader','editor','publisher']);
    select jsonb_build_object('id',id,'revision',revision,'payload',payload,'saved_at',saved_at) into result
      from tct_newsroom_private.new_article_revisions where id=p_id order by revision desc limit 1;
    return coalesce(result,'null'::jsonb);
end $$;

create function public.tct_newsroom_new_draft_save(p_key text,p_generation text,p_id uuid,p_expected_revision bigint,p_payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare current_revision bigint; fields text[]; k text; cap integer; saved timestamptz;
begin
    perform tct_newsroom_private.editor_permission(p_key,p_generation,array['editor','publisher']);
    if p_id is null or p_id::text !~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
       or p_expected_revision is null or p_expected_revision not between 0 and 499
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text)>360000 then
        raise exception 'invalid new draft' using errcode='22023';
    end if;
    fields:=array['headline','teaser','body','body_html','image_url','carousel_json','category',
      'county','town','byline','publish_on','sponsor_name','sponsor_url'];
    if not (p_payload ?& fields) or (select count(*) from jsonb_object_keys(p_payload))<>cardinality(fields) then
        raise exception 'invalid new draft fields' using errcode='22023';
    end if;
    foreach k in array fields loop
        cap:=case k when 'headline' then 350 when 'teaser' then 2000 when 'body' then 120000
          when 'body_html' then 220000 when 'image_url' then 4096 when 'carousel_json' then 120000
          when 'category' then 40 when 'county' then 40 when 'town' then 100 when 'byline' then 100
          when 'publish_on' then 10 when 'sponsor_name' then 200 when 'sponsor_url' then 2048 end;
        if jsonb_typeof(p_payload->k) is distinct from 'string' or length(p_payload->>k)>cap then
            raise exception 'invalid new draft field value' using errcode='22023';
        end if;
    end loop;
    if trim(p_payload->>'headline')='' or p_payload->>'category' not in
       ('martin','st_lucie','indian_river','local_gov','crime','business','sports','things_to_do','florida')
       or p_payload->>'county' not in ('','martin','st_lucie','indian_river','regional','other')
       or p_payload->>'publish_on' !~ '^\d{4}-\d{2}-\d{2}$'
       or (p_payload->>'publish_on')::date is null then
        raise exception 'invalid new draft metadata' using errcode='22023';
    end if;
    if p_payload->>'category' in ('martin','st_lucie','indian_river') and
       p_payload->>'county'<>p_payload->>'category' then
        raise exception 'conflicting county' using errcode='22023';
    end if;
    perform tct_newsroom_private.validate_draft_media(p_payload);
    -- Serialize append and cap checks. No mutation or deletion of earlier drafts.
    perform pg_advisory_xact_lock(155048271,163788221);
    select coalesce(max(revision),0) into current_revision
      from tct_newsroom_private.new_article_revisions where id=p_id;
    if current_revision<>p_expected_revision then
        raise exception 'new draft revision changed' using errcode='23505';
    end if;
    if current_revision=0 and
       (select count(*) from tct_newsroom_private.new_article_revisions where revision=1)>=1000 then
        raise exception 'new draft capacity reached' using errcode='22023';
    end if;
    insert into tct_newsroom_private.new_article_revisions(id,revision,payload,actor,generation)
      values(p_id,current_revision+1,p_payload,auth.uid(),p_generation)
      returning saved_at into saved;
    return jsonb_build_object('id',p_id,'revision',current_revision+1,'payload',p_payload,'saved_at',saved);
end $$;

revoke all on function public.tct_newsroom_new_draft_index(text,text) from public,anon,authenticated;
revoke all on function public.tct_newsroom_new_draft_read(text,text,uuid) from public,anon,authenticated;
revoke all on function public.tct_newsroom_new_draft_save(text,text,uuid,bigint,jsonb) from public,anon,authenticated;
grant execute on function public.tct_newsroom_new_draft_index(text,text) to authenticated;
grant execute on function public.tct_newsroom_new_draft_read(text,text,uuid) to authenticated;
grant execute on function public.tct_newsroom_new_draft_save(text,text,uuid,bigint,jsonb) to authenticated;
