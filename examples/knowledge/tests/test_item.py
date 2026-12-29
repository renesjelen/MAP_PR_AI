def test_card(client):
    assert client.get("/items/1").status_code == 200
