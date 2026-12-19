def test_delete_user_who_owns_recipes(api_client, admin_user, user_tuple):
    keeper, leaver = user_tuple
    slug = api_client.post("/api/recipes", json={"name": "Orphan pie"}, headers=leaver.token).json()
    api_client.delete(f"/api/admin/users/{leaver.user_id}", headers=admin_user.token)
    api_client.get(f"/api/recipes/{slug}", headers=keeper.token)
