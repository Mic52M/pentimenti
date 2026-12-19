from datetime import UTC, datetime
from mealie.services.scheduler.tasks.create_timeline_events import create_mealplan_timeline_events

def test_manual_entry_then_daily_task(api_client, unique_user):
    h = unique_user.token
    slug = api_client.post("/api/recipes", json={"name": "Soup"}, headers=h).json()
    rid = api_client.get(f"/api/recipes/{slug}", headers=h).json()["id"]
    now = datetime.now(UTC)
    api_client.post("/api/households/mealplans", headers=h,
                    json={"date": now.date().isoformat(), "entryType": "dinner", "recipeId": rid})
    api_client.post("/api/recipes/timeline/events", headers=h, json={
        "recipeId": rid, "userId": str(unique_user.user_id), "subject": "I cooked it", "eventType": "comment", "timestamp": now.isoformat()})
    api_client.patch(f"/api/recipes/{slug}/last-made", json={"timestamp": now.isoformat()}, headers=h)
    create_mealplan_timeline_events()
    api_client.get("/api/recipes/timeline/events", params={"queryFilter": f'recipe_id="{rid}"'}, headers=h)
