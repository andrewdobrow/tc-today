import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from rehearse_newsroom_migration import SOURCE,TARGET,SOURCE_ID,TARGET_ID,exact_owner,verify_retirement_delta

def record(slug,pub):
    return {"slug":slug,"canonical_slug":slug,"publication_id":pub,"canonical_publication_id":pub}

class MigrationRehearsalTests(unittest.TestCase):
    def test_exact_canonical_owner(self):
        row=record(SOURCE,SOURCE_ID)
        self.assertIs(exact_owner([row],SOURCE,SOURCE_ID),row)
        self.assertIsNone(exact_owner([],SOURCE,SOURCE_ID,optional=True))
        with self.assertRaises(ValueError):
            exact_owner([row,record("other",SOURCE_ID)],SOURCE,SOURCE_ID)
        with self.assertRaises(ValueError):
            exact_owner([{**row,"canonical_slug":"other"}],SOURCE,SOURCE_ID)

    def test_only_reviewed_retirement_is_allowed(self):
        rows=[record(SOURCE,SOURCE_ID),record(TARGET,TARGET_ID),record("other","p:other")]
        verify_retirement_delta(rows,rows[1:],{"old":"other"},{"old":"other",SOURCE:TARGET})
        with self.assertRaises(ValueError):
            verify_retirement_delta(rows,rows[1:2],{"old":"other"},{"old":"other",SOURCE:TARGET})
        with self.assertRaises(ValueError):
            verify_retirement_delta(rows,rows[1:],{"old":"other"},{"old":TARGET,SOURCE:TARGET})
