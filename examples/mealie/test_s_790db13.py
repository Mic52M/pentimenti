def test_paginate_tied_rows(api_client, unique_user):
    h = unique_user.token
    for i in range(4):
        api_client.post("/api/recipes", json={"name": f"Tied {i}"}, headers=h)
    for page in (1, 2):
        api_client.get("/api/recipes", params={"page": page, "perPage": 2, "orderBy": "rating"}, headers=h)
