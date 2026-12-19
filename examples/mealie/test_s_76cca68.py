def test_owner_gives_recipe_away_and_stranger_tries(api_client, user_tuple):
    a, b = user_tuple
    slug = api_client.post("/api/recipes", json={"name": "Family cake"}, headers=a.token).json()
    api_client.patch(f"/api/recipes/{slug}", json={"userId": str(a.user_id)}, headers=b.token)
    api_client.patch(f"/api/recipes/{slug}", json={"userId": str(b.user_id)}, headers=a.token)
    api_client.get(f"/api/recipes/{slug}", headers=a.token)

def test_stranger_takes_a_recipe(api_client, user_tuple):
    a, b = user_tuple
    slug = api_client.post("/api/recipes", json={"name": "Secret cake"}, headers=a.token).json()
    api_client.patch(f"/api/recipes/{slug}", json={"userId": str(b.user_id)}, headers=b.token)
    api_client.patch(f"/api/recipes/{slug}", json={"userId": "8a3fb1f0-1f9d-4b6e-9d2b-3d6b6a1f0c11"}, headers=a.token)
    api_client.get(f"/api/recipes/{slug}", headers=a.token)
