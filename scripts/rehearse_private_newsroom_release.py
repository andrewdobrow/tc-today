"""A real-data private edit → Git tree → static release → rollback rehearsal.

No remote Git, credentials, hosting service, public deployment or live edits.
Run on the disposable migration workflow checkout only.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"newsroom"))
from newsroom import connect as editor_connect, import_archive, get_article, save_draft, FIELDS
from content_contract import connect as audit_connect, audit
from stage_publish import stage_revision
from editorial_authority import connect, approve, stage_hash, state, replay, GENESIS
from public_artifact import verify, build
from public_reference_projection import INDEXES
from private_release import PrivateReleaseStore, valid_release
from publish_transaction import git, git_text, inventory, project_tree
from artifact_readback import http_readback
from migration_compatibility import EXAMPLES

MARKER=" — private rehearsal only"

def rehearse(root, baseline, scratch):
    if scratch.exists() or scratch.is_relative_to(root) or root.is_relative_to(scratch):
        raise ValueError("Choose a new private scratch directory outside source")
    scratch.mkdir(mode=0o700)
    # No edits to source yet; register the actual verified, browser-tested artifact.
    original=verify(root,baseline)
    store=PrivateReleaseStore(scratch/"releases")
    base=store.register(root,baseline)
    prior=store.switch(store.pointer(),base)
    audit_path=scratch/"audit.sqlite3"
    with closing(audit_connect(audit_path)) as db:audit(root,db)
    with closing(editor_connect(scratch/"editor.sqlite3")) as editor, closing(connect(scratch/"ledger.sqlite3",create=True)) as ledger:
        count,_=import_archive(editor,root)
        head=GENESIS
        for i,slug in enumerate(EXAMPLES):
            article=get_article(editor,slug)
            if article is None:raise ValueError("Missing real edit regression: "+slug)
            values={k:article[k] for k in FIELDS}
            values["headline"]+=MARKER
            save_draft(editor,slug,0,article["digest"],values)
            stage=scratch/("approval-"+str(i))
            stage_revision(editor,root,audit_path,slug,1,stage)
            head=approve(ledger,stage,head,stage_hash(stage))["id"]
        overlay=scratch/"replay"
        replay(root,ledger,overlay,public_presentation=True)
    # The private Git transaction's exact tree boundary, not a simulated
    # allowlist. Commit only the disposable rendered baseline locally.
    git(root,"add","-A",bare=False)
    git(root,"commit","--allow-empty","-qm","Private rendered migration baseline",bare=False)
    tip=git_text(root,"rev-parse","HEAD",bare=False)
    repo=Path(git_text(root,"rev-parse","--absolute-git-dir",bare=False))
    tree,m=project_tree(repo,tip,root,inventory(repo,tip),overlay,scratch/"private-index")
    paths={x["path"] for x in m["files"]}
    if not INDEXES<=paths:
        raise ValueError("Actual copy replay did not exercise both public indexes: "+str(INDEXES-paths))
    if m["diagnostics"]:
        raise ValueError("Unresolved actual approval reference: "+json.dumps(m["diagnostics"]))
    # A recognized private evidence file must remain byte-identical in the
    # actual Git tree, not merely be excluded from the public artifact.
    evidence_path="data/editorial_observability.json"
    if evidence_path in paths or git(repo,"show",tip+":"+evidence_path)!=git(repo,"show",tree+":"+evidence_path):
        raise ValueError("CMS approval altered private editorial engine evidence")
    before_rows={r["slug"]:r for r in json.loads((root/"archive.json").read_text())}
    # Apply exactly the locally verified tree to the disposable working copy;
    # the repo HEAD, private indexes and original registered release stay intact.
    for rel in paths:
        (root/rel).write_bytes((overlay/"rendered"/rel).read_bytes())
    try:
        after_rows={r["slug"]:r for r in json.loads((root/"archive.json").read_text())}
        for slug in EXAMPLES:
            expected=dict(before_rows[slug])
            expected["headline"]+=MARKER
            if expected.get("seo_title")==before_rows[slug]["headline"]:
                expected["seo_title"]+=MARKER
            if after_rows[slug]!=expected:raise ValueError("Edit altered unrelated archive fields "+slug)
        if any(after_rows[k]!=v for k,v in before_rows.items() if k not in EXAMPLES) or before_rows.keys()!=after_rows.keys():
            raise ValueError("Private edit altered another article")
        candidate_bundle=scratch/"candidate"
        candidate=build(root,candidate_bundle)
        changed=store.register(root,candidate_bundle)
        if changed==base:raise ValueError("Private edit produced unchanged release")
        active=store.switch(prior,changed)
        active_readback=http_readback(store.path/changed/"site",valid_release(store.path/changed,changed))
        if active_readback["real_infusions_gallery"]!=5:raise ValueError("Sponsored gallery not preserved")
        restored=store.switch(active,base,rollback=True)
        restored_readback=http_readback(store.path/base/"site",valid_release(store.path/base,base))
        if restored["active"]!=original["fingerprint"] or restored["generation"]!=3 or restored_readback!=active_readback:
            raise ValueError("Rollback did not restore exact original release")
    finally:
        # Always return the disposable checkout to the original bytes, even
        # if readback fails. No reset, push or external repository changes.
        for rel in paths:
            (root/rel).write_bytes(git(repo,"show",tip+":"+rel))
    if verify(root,baseline)["fingerprint"]!=base:raise ValueError("Original source/artifact changed")
    if git_text(root,"status","--porcelain",bare=False):raise ValueError("Disposable source was not restored")
    return {"imported":count,"approved":len(EXAMPLES),"git_tree":tree,
            "changed_paths":len(paths),"public_indexes":sorted(INDEXES),
            "baseline":base,"candidate":changed,"restored":restored["active"],
            "generation":restored["generation"],"candidate_http":active_readback,
            "rollback_http":restored_readback,"production_enabled":False}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path.cwd())
    p.add_argument("--baseline",type=Path,required=True)
    p.add_argument("--scratch",type=Path,required=True)
    p.add_argument("--disposable-checkout",action="store_true",required=True)
    a=p.parse_args()
    print("TCT_PRIVATE_RELEASE "+json.dumps(rehearse(a.root.resolve(),a.baseline.resolve(),a.scratch.resolve()),sort_keys=True),flush=True)
