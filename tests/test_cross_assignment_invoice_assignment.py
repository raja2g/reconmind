"""The invoice group's assignment field takes part in the cross-assignment text link."""
from types import SimpleNamespace

from reconmind.rules.cross_assignment import _components, _group_text


def _unit(text):
    return SimpleNamespace(lines=[SimpleNamespace(text=text)])


def _invoice(key, assignment, text="Vehicle service invoice"):
    return SimpleNamespace(group_key=key, assignment=assignment, residual_lease=[], residual_invoice=[_unit(text)])


def _lease(key, assignment):
    return SimpleNamespace(group_key=key, assignment=assignment, residual_lease=[_unit("Lease payment")],
                           residual_invoice=[])


def test_group_text_contains_the_normalised_assignment():
    assert "CONT12345" in _group_text(_invoice("I", "cont/12345"))


def test_invoice_assignment_links_despite_format_differences():
    comps = _components([_lease("L", "CONT 12345")], [_invoice("I", "cont/12345")])
    assert len(comps) == 1
    leases, invoices = comps[0]
    assert [r.group_key for r in leases] == ["L"] and [r.group_key for r in invoices] == ["I"]


def test_text_link_still_works():
    comps = _components([_lease("L", "CONT12345")], [_invoice("I", "PO4500456/2026", text="contract cont-12345 service")])
    assert len(comps) == 1


def test_no_link_when_neither_text_nor_assignment_names_the_lease():
    assert _components([_lease("L", "VOLVO XC90")], [_invoice("I", "PO4500456/2026")]) == []


def test_short_lease_keys_never_link():
    assert _components([_lease("L", "AB12")], [_invoice("I", "AB12")]) == []
