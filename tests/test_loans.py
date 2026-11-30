"""B34: lending tracker."""
from datetime import date, timedelta

from app import db


def test_lend_show_and_return(client, add):
    book = add("Dune")
    loan = client.post(f"/api/books/{book['id']}/lend", json={"borrower": "Sam"}).json()
    assert loan["borrower"] == "Sam" and loan["lent_at"] == date.today().isoformat() and not loan["overdue"]
    page = client.get(f"/api/books/{book['id']}").json()
    assert page["loan"]["borrower"] == "Sam"
    assert [x["title"] for x in client.get("/api/loans").json()["lent"]] == ["Dune"]
    assert client.get("/api/config").json()["lent"] == 1
    assert client.post(f"/api/loans/{loan['id']}/return").json()["returned_at"]
    assert client.get(f"/api/books/{book['id']}").json()["loan"] is None
    assert client.get("/api/loans").json()["lent"] == []
    assert client.get("/api/loans").json()["borrowers"] == ["Sam"]


def test_cannot_lend_twice_or_without_a_name(client, add):
    book = add("Dune")
    assert client.post(f"/api/books/{book['id']}/lend", json={"borrower": " "}).status_code == 422
    client.post(f"/api/books/{book['id']}/lend", json={"borrower": "Sam"})
    assert client.post(f"/api/books/{book['id']}/lend", json={"borrower": "Kim"}).status_code == 409
    assert client.post("/api/books/999/lend", json={"borrower": "Kim"}).status_code == 404


def test_old_loans_are_flagged_overdue(client, add):
    book = add("Dune")
    old = (date.today() - timedelta(weeks=db.LOAN_WEEKS, days=1)).isoformat()
    client.post(f"/api/books/{book['id']}/lend", json={"borrower": "Sam", "lent_at": old})
    assert client.get("/api/loans").json()["lent"][0]["overdue"] is True
    assert client.post(f"/api/books/{book['id']}/lend", json={"borrower": "x", "lent_at": "soon"}).status_code == 422


def test_deleting_a_book_removes_its_loans(client, add):
    book = add("Dune")
    client.post(f"/api/books/{book['id']}/lend", json={"borrower": "Sam"})
    client.delete(f"/api/books/{book['id']}")
    assert client.get("/api/loans").json()["lent"] == []
