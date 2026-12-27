import pytest
from fastapi.testclient import TestClient

from web.app import app, examples

client = TestClient(app)


def test_there_is_an_accepted_and_a_reviewed_example():
    assert {"accept", "review"} <= {e["outcome"] for e in examples().values()}


@pytest.mark.parametrize("bill", sorted(examples()))
def test_saved_example_still_gives_its_verdict(bill):
    e = client.get(f"/api/examples/{bill}").json()
    assert e["verdict"]["outcome"] == examples()[bill]["outcome"]
    assert len(e["pages"]) == e["page_count"]
    for n in (1, e["page_count"]):
        assert client.get(f"/api/examples/{bill}/pages/{n}.jpg").status_code == 200


def first_charge(e):
    return next((p["page"], i) for p in e["pages"] for i, r in enumerate(p["rows"]) if r["t"] == "charge")


@pytest.mark.parametrize("change", [{"action": "delete"}, {"action": "amount", "value": "1.23"},
                                    {"action": "amount", "value": "nonsense"}])  # fmt: skip
def test_damage_is_caught_and_does_not_stick(change):
    bill = next(b for b, e in examples().items() if e["outcome"] == "accept")
    page, row = first_charge(examples()[bill])
    url = f"/api/examples/{bill}/check"
    r = client.post(url, json={"edits": [{"page": page, "row": row, **change}]})
    assert r.json()["outcome"] == "review"
    assert client.post(url, json={"edits": []}).json()["outcome"] == "accept"


def test_bad_requests():
    bill = next(iter(examples()))
    assert client.get("/api/examples/nope").status_code == 404
    assert client.get(f"/api/examples/{bill}/pages/999.jpg").status_code == 404
    bad = {"edits": [{"page": 999, "row": 0, "action": "delete"}]}
    assert client.post(f"/api/examples/{bill}/check", json=bad).status_code == 422


def test_deployment_entry_point_serves_the_site():
    import app as entry

    assert entry.app is app
    assert client.get("/").status_code == 200
