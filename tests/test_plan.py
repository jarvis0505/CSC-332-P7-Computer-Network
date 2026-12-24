import ipaddress
import pathlib
import tempfile
import unittest

from campusnet import check, generate
from campusnet.vlsm import PlanError, plan, prefix_for

CAMPUS = pathlib.Path(__file__).parents[1] / "config" / "campus.json"


def demand(*pairs):
    return [{"name": f"V{v}", "vlan": v, "hosts": h} for v, h in pairs]


class VlsmTests(unittest.TestCase):
    def test_matches_proposal_table(self):
        _, by, _ = generate.load(CAMPUS)
        self.assertEqual({v: str(s.network) for v, s in by.items()}, {
            20: "172.16.0.0/23", 50: "172.16.2.0/24", 30: "172.16.3.0/24",
            10: "172.16.4.0/25", 40: "172.16.4.128/26", 60: "172.16.4.192/27"})

    def test_boundary_includes_gateway(self):
        self.assertEqual(prefix_for(253), 24)       # 253 + gateway = 254 usable
        self.assertEqual(prefix_for(254), 23)
        self.assertEqual(prefix_for(1), 30)

    def test_no_overlap_and_enough_capacity(self):
        nets = plan("10.0.0.0/22", demand((2, 60), (3, 200), (4, 5), (5, 100), (6, 1)))
        for i, a in enumerate(nets):
            self.assertGreaterEqual(a.capacity, a.hosts + 1)
            self.assertTrue(a.network.subnet_of(ipaddress.ip_network("10.0.0.0/22")))
            for b in nets[i + 1:]:
                self.assertFalse(a.network.overlaps(b.network))

    def test_too_big_is_rejected(self):
        with self.assertRaises(PlanError):
            plan("172.16.0.0/20", demand((10, 4000), (20, 500)))

    def test_reserved_network_is_skipped(self):
        nets = plan("10.0.0.0/24", demand((10, 20), (20, 20)), ["10.0.0.0/30"])
        self.assertEqual([str(n.network) for n in nets], ["10.0.0.32/27", "10.0.0.64/27"])

    def test_bad_input(self):
        for bad in (0, -1, "5", True):
            with self.assertRaises(PlanError):
                prefix_for(bad)
        with self.assertRaises(PlanError):
            plan("10.0.0.0/24", demand((10, 5), (10, 5)))


class GenerateCheckTests(unittest.TestCase):
    def write(self, edit=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        generate.main(["--input", str(CAMPUS), "--out", tmp.name])
        if edit:
            name, old, new = edit
            f = pathlib.Path(tmp.name) / name
            text = f.read_text()
            self.assertIn(old, text)
            f.write_text(text.replace(old, new, 1))
        return check.check_dir(CAMPUS, tmp.name)

    def test_generated_files_pass_the_checker(self):
        self.assertEqual(self.write(), (6, []))

    def test_checker_finds_mistakes(self):
        cases = [
            (("R2.cfg", " ip access-group CAMPUS-GUARD in\n", ""), "no CAMPUS-GUARD"),
            # An applied ACL is not enough: a lost or shadowed deny rule must be found too.
            (("R2.cfg", " deny ip 172.16.0.0 0.0.1.255 172.16.4.128 0.0.0.63\n", ""), "CAMPUS-GUARD rules"),
            (("R2.cfg", "CAMPUS-GUARD\n deny", "CAMPUS-GUARD\n permit ip any any\n deny"), "CAMPUS-GUARD rules"),
            (("R1.cfg", "172.16.4.1 255.255.255.128", "172.16.4.1 255.255.255.0"), "should have"),
            (("R1.cfg", " overload", ""), "PAT"),
            (("AccessB.cfg", "switchport access vlan 30", "switchport access vlan 20"), "should be in VLAN 30"),
            (("CoreA.cfg", "allowed vlan 10,40,60", "allowed vlan 10,40"), "expected"),
        ]
        for edit, expected in cases:
            with self.subTest(edit=edit[0]):
                _, problems = self.write(edit)
                self.assertTrue(any(expected in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
