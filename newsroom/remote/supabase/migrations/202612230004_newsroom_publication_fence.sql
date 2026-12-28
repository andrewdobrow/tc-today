-- Phase 17. Disabled until a scoped publication key is deliberately provisioned.
-- No automatic timeout: a crashed publisher may still have an in-flight
-- external Git/Pages operation. An administrator must reconcile it first.
begin;
create table tct_newsroom_private.publication_backend (
 singleton boolean primary key default true check(singleton),
 enabled boolean not null default false,
 key_sha256 text not null check(key_sha256 ~ '^[0-9a-f]{64}$')
);
create table tct_newsroom_private.publication_runs (
 fence bigint generated always as identity primary key,
 token_sha256 text not null unique check(token_sha256 ~ '^[0-9a-f]{64}$'),
 writer text not null check(writer in ('news','events','hotfix')),
 phase text not null check(phase in ('push','deploy')),
 approval_head text not null check(approval_head ~ '^[0-9a-f]{64}$'),
 base_commit text not null check(base_commit ~ '^[0-9a-f]{40}$'),
 candidate_commit text not null check(candidate_commit ~ '^[0-9a-f]{40}$'),
 fingerprint text not null check(fingerprint ~ '^[0-9a-f]{64}$'),
 started_at timestamptz not null default now(),
 finished_at timestamptz,
 check(phase <> 'deploy' or base_commit=candidate_commit)
);
create unique index tct_newsroom_one_publication on tct_newsroom_private.publication_runs ((true)) where finished_at is null;
alter table tct_newsroom_private.publication_backend enable row level security;
alter table tct_newsroom_private.publication_runs enable row level security;
revoke all on tct_newsroom_private.publication_backend,tct_newsroom_private.publication_runs from public,anon,authenticated,service_role;
revoke all on sequence tct_newsroom_private.publication_runs_fence_seq from public,anon,authenticated,service_role;

-- All approval and release paths already serialize on the same head row.
-- Reject head movement transactionally, including indirect legacy RPC calls.
create function tct_newsroom_private.fence_approval_head() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 if new.digest is distinct from old.digest and exists(
   select 1 from tct_newsroom_private.publication_runs where finished_at is null
 ) then raise exception 'publication in progress; retry editorial approval after reconciliation' using errcode='55P03'; end if;
 return new;
end;
$$;
revoke all on function tct_newsroom_private.fence_approval_head() from public,anon,authenticated,service_role;
create trigger tct_newsroom_fence_head before update on tct_newsroom_private.head
for each row execute function tct_newsroom_private.fence_approval_head();

-- Different from the read key/editor validation key. This narrow RPC can only
-- acquire, verify, and complete a fenced publication, never read draft bytes,
-- append approvals, push Git or deploy Pages. The per-run token is independent.
create function public.tct_newsroom_publication_fence(
 p_key text,p_action text,p_token text,p_fence bigint,p_writer text,p_phase text,
 p_head text,p_base text,p_candidate text,p_fingerprint text
) returns jsonb language plpgsql security definer set search_path='' as $$
declare h text; r tct_newsroom_private.publication_runs%rowtype; tok text;
begin
 if p_key is null or p_key !~ '^[0-9a-f]{64}$' then
   raise exception 'publication access denied' using errcode='42501'; end if;
 perform 1 from tct_newsroom_private.publication_backend b where b.singleton and b.enabled
    and b.key_sha256=encode(sha256(convert_to(p_key,'UTF8')),'hex') for share;
 if not found then raise exception 'publication access denied' using errcode='42501'; end if;
 if p_action is null or p_action not in ('acquire','check','finish') or
    p_token is null or p_token !~ '^[0-9a-f]{64}$' or p_fence is null or p_fence<0 or
    p_writer is null or p_writer not in ('news','events','hotfix') or
    p_phase is null or p_phase not in ('push','deploy') or (p_writer='hotfix' and p_phase='push') or
    p_head is null or p_head !~ '^[0-9a-f]{64}$' or p_base is null or p_base !~ '^[0-9a-f]{40}$' or
    p_candidate is null or p_candidate !~ '^[0-9a-f]{40}$' or (p_phase='deploy' and p_candidate<>p_base) or
    p_fingerprint is null or p_fingerprint !~ '^[0-9a-f]{64}$' then
   raise exception 'invalid publication envelope' using errcode='22023';
 end if;
 tok:=encode(sha256(convert_to(p_token,'UTF8')),'hex');
 -- Same serialization point as approval and release; CAS checked after lock.
 select digest into strict h from tct_newsroom_private.head where singleton for update;
 if p_action='acquire' then
   if p_fence<>0 or h<>p_head then raise exception 'stale approval head' using errcode='40001'; end if;
   if exists(select 1 from tct_newsroom_private.publication_runs where finished_at is null) then
     raise exception 'publication already in progress' using errcode='55P03'; end if;
   insert into tct_newsroom_private.publication_runs(token_sha256,writer,phase,approval_head,base_commit,candidate_commit,fingerprint)
   values(tok,p_writer,p_phase,p_head,p_base,p_candidate,p_fingerprint) returning * into r;
 else
   select * into r from tct_newsroom_private.publication_runs where fence=p_fence and token_sha256=tok;
   if not found or r.writer<>p_writer or r.phase<>p_phase or r.approval_head<>p_head or
      r.base_commit<>p_base or r.candidate_commit<>p_candidate or r.fingerprint<>p_fingerprint then
      raise exception 'publication fence identity mismatch' using errcode='42501'; end if;
   -- Exact completion retry is idempotent; it cannot touch a newer lease.
   if r.finished_at is not null then
     if p_action='finish' then
       return jsonb_build_object('status','finished','fence',r.fence,'head',r.approval_head,'fingerprint',r.fingerprint);
     end if;
     raise exception 'publication fence is closed' using errcode='40001';
   end if;
   if h<>p_head then raise exception 'stale approval head' using errcode='40001'; end if;
   if p_action='finish' then
     update tct_newsroom_private.publication_runs set finished_at=now() where fence=r.fence;
   end if;
 end if;
 return jsonb_build_object('status',case when p_action='finish' then 'finished' else 'held' end,
   'fence',r.fence,'head',r.approval_head,'fingerprint',r.fingerprint);
end;
$$;
revoke all on function public.tct_newsroom_publication_fence(text,text,text,bigint,text,text,text,text,text,text)
 from public,anon,authenticated,service_role;
grant execute on function public.tct_newsroom_publication_fence(text,text,text,bigint,text,text,text,text,text,text) to anon;
commit;
