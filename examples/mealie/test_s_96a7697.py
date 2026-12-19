def test_update_item_without_mentioning_references(api_client, unique_user):
    h = unique_user.token
    slug = api_client.post("/api/recipes", json={"name": "Bread"}, headers=h).json()
    recipe = api_client.get(f"/api/recipes/{slug}", headers=h).json()
    recipe["recipeIngredient"] = [{"note": "flour", "quantity": 2}]
    api_client.put(f"/api/recipes/{slug}", json=recipe, headers=h)
    lst = api_client.post("/api/households/shopping/lists", json={"name": "Weekly"}, headers=h).json()
    api_client.post(f"/api/households/shopping/lists/{lst['id']}/recipe", json=[{"recipeId": recipe["id"]}], headers=h)
    item = api_client.get(f"/api/households/shopping/lists/{lst['id']}", headers=h).json()["listItems"][0]
    api_client.put(f"/api/households/shopping/items/{item['id']}", headers=h,
                   json={"shoppingListId": lst["id"], "note": "flour 00", "quantity": 2})
    api_client.get(f"/api/households/shopping/lists/{lst['id']}", headers=h)
