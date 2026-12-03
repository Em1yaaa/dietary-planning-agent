from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

import app.api as api_module
from app.core import RecipeRepository, load_profiles
from app.knowledge_graph import Neo4jKnowledgeGraph, Neo4jSettings


class FakeResult:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = records


class FakeDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.verified = 0
        self.closed = False

    def verify_connectivity(self) -> None:
        self.verified += 1

    def close(self) -> None:
        self.closed = True

    def execute_query(
        self,
        query: str,
        parameters_: dict[str, Any],
        database_: str,
    ) -> FakeResult:
        self.calls.append((query, parameters_, database_))
        if "AS nodes, relationships, recipes" in query:
            return FakeResult([{
                "nodes": 4521, "relationships": 13200, "recipes": 2000, "users": 50,
            }])
        if "AS recipe, ingredientNames" in query:
            return FakeResult([{
                "recipe": {
                    "id": "recipe-1", "name": "番茄炒蛋", "minutes": 15,
                    "source_row": 20, "key": "dataset|recipe|recipe-1",
                },
                "ingredientNames": ["番茄", "鸡蛋"],
            }])
        if "RETURN recipe.id AS recipeId" in query:
            return FakeResult([{
                "recipeId": "recipe-1",
                "relationshipType": "USES",
                "targetLabel": "FotileIngredient",
                "target": {"key": "dataset|ingredient|番茄", "name": "番茄",
                           "dataset": "dataset", "private_note": "private"},
            }, {
                "recipeId": "recipe-1",
                "relationshipType": "USES",
                "targetLabel": "FotileUser",
                "target": {"key": "private", "name": "private"},
            }])
        if "RETURN properties(profile) AS profile" in query:
            return FakeResult([{
                "profile": {
                    "id": "3", "gender": "男", "age": 45, "bmi": 24.1,
                    "height_cm": 180.1, "weight_kg": 78.2, "activity_level": "高",
                    "pregnancy_stage": None, "key": "dataset|profile|3",
                },
                "entityTerms": ["高血压", "花生", "控糖"],
            }])
        if "RETURN profile.id AS profileId" in query:
            return FakeResult([{
                "profileId": "3",
                "relationshipType": "HAS_STATUS",
                "targetLabel": "FotileHealthStatus",
                "target": {"key": "dataset|health-status|高血压", "name": "高血压"},
            }])
        return FakeResult([])


def configured_service(driver: FakeDriver | None = None) -> tuple[Neo4jKnowledgeGraph, FakeDriver]:
    repository = RecipeRepository.load()
    fake = driver or FakeDriver()
    settings = Neo4jSettings("bolt://neo4j.test:7687", "neo4j", "secret", "neo4j")
    return Neo4jKnowledgeGraph(
        repository, settings, lambda *_args, **_kwargs: fake, profiles=load_profiles(),
    ), fake


def test_unconfigured_status_does_not_attempt_a_connection() -> None:
    service = Neo4jKnowledgeGraph(
        RecipeRepository.load(),
        Neo4jSettings("", "neo4j", "", "neo4j"),
    )

    status = service.status()

    assert status["configured"] is False
    assert status["connected"] is False
    assert "users" not in status
    assert "NEO4J_URI" in status["message"]


def test_sync_projects_all_recipes_without_mutating_the_repository() -> None:
    service, driver = configured_service()
    original_ids = [recipe.recipe_id for recipe in service.repository.recipes]

    result = service.sync(batch_size=250)

    projected_rows = [
        row
        for query, parameters, _database in driver.calls
        if "MERGE (recipe:FotileRecipe" in query
        for row in parameters["rows"]
    ]
    projected_profiles = [
        row
        for query, parameters, _database in driver.calls
        if "MERGE (profile:FotileUser" in query
        for row in parameters["rows"]
    ]
    assert result["status"] == "synced"
    assert result["source_recipes"] == 2000
    assert len(projected_rows) == 2000
    assert result["source_users"] == 50
    assert len(projected_profiles) == 50
    assert any(row["metrics"] for row in projected_profiles)
    assert any(row["allergens"] for row in projected_profiles)
    assert [recipe.recipe_id for recipe in service.repository.recipes] == original_ids
    assert all(row["ingredients"] for row in projected_rows)
    assert any("CREATE CONSTRAINT fotile_recipe_key" in query for query, _, _ in driver.calls)
    assert any("CREATE CONSTRAINT fotile_user_key" in query for query, _, _ in driver.calls)


def test_graph_query_returns_typed_nodes_and_relationships() -> None:
    service, driver = configured_service()

    graph = service.graph("番茄", recipe_limit=12, edge_limit=88)

    assert graph["nodes"][0]["type"] == "recipe"
    assert graph["nodes"][0]["label"] == "番茄炒蛋"
    assert graph["nodes"][1]["type"] == "ingredient"
    assert len(graph["nodes"]) == 2
    assert graph["nodes"][1]["properties"] == {"name": "番茄"}
    assert "users" not in graph["summary"]
    assert graph["edges"] == [{
        "id": "edge:0:recipe-1:dataset|ingredient|番茄",
        "source": "recipe:recipe-1",
        "target": "entity:dataset|ingredient|番茄",
        "type": "USES",
        "label": "使用食材",
    }]
    query_call = next(parameters for query, parameters, _ in driver.calls
                      if "AS recipe, ingredientNames" in query)
    assert query_call["query"] == "番茄"
    assert query_call["recipeLimit"] == 12
    for query, parameters, _ in driver.calls:
        assert "FotileUser" not in parameters["targets"].values()
        assert "FotileHealthMetric" not in parameters["targets"].values()
        assert "[$targets[type(relationship)]]" in query


def test_relation_budget_is_shared_fairly_across_recipes() -> None:
    records = [
        {"recipeId": "r1", "relationshipType": "TAGGED_AS", "target": {"name": "晚餐"}},
        {"recipeId": "r1", "relationshipType": "USES", "target": {"name": "番茄"}},
        {"recipeId": "r1", "relationshipType": "USES", "target": {"name": "鸡蛋"}},
        {"recipeId": "r2", "relationshipType": "FROM_SOURCE", "target": {"name": "recipes.csv"}},
        {"recipeId": "r2", "relationshipType": "USES", "target": {"name": "豆腐"}},
        {"recipeId": "r3", "relationshipType": "USES", "target": {"name": "白菜"}},
    ]

    labels = {"USES": "FotileIngredient", "TAGGED_AS": "FotileTag", "FROM_SOURCE": "FotileSource"}
    for record in records:
        record["targetLabel"] = labels[record["relationshipType"]]
    selected = Neo4jKnowledgeGraph._fair_relation_records(records, ["r1", "r2", "r3"], 2)

    # The effective budget is never smaller than the visible recipe count.
    assert [record["recipeId"] for record in selected] == ["r1", "r2", "r3"]
    assert all(record["relationshipType"] == "USES" for record in selected)


def test_profile_graph_query_returns_health_relationships() -> None:
    service, driver = configured_service()

    graph = service.profile_graph("用户 3", profile_limit=12, edge_limit=96)

    assert graph["nodes"][0]["type"] == "profile"
    assert graph["nodes"][0]["label"] == "用户 3"
    assert graph["nodes"][1]["type"] == "health_status"
    assert graph["edges"][0]["type"] == "HAS_STATUS"
    query_call = next(parameters for query, parameters, _ in driver.calls
                      if "RETURN properties(profile) AS profile" in query)
    assert query_call["query"] == "3"
    assert query_call["profileIdOnly"] is True
    assert query_call["profileLimit"] == 12


def test_profile_relation_budget_rotates_across_relation_types() -> None:
    relationship_types = [
        "HAS_STATUS", "ALLERGIC_TO", "HAS_GOAL", "PREFERS_TASTE",
        "HAS_METRIC", "HAS_ATTRIBUTE",
    ]
    records = [
        {
            "profileId": "3", "relationshipType": relationship_type,
            "target": {"name": relationship_type},
        }
        for relationship_type in relationship_types
    ]

    selected = Neo4jKnowledgeGraph._fair_profile_relation_records(records, ["3"], 6)

    assert [record["relationshipType"] for record in selected] == relationship_types


def test_knowledge_graph_api_contract(monkeypatch) -> None:
    payload = {
        "nodes": [{"id": "recipe:1", "label": "测试菜", "type": "recipe", "properties": {}}],
        "edges": [],
        "summary": {"recipes": 2000},
        "query": "测试",
    }

    class StubGraph:
        configured = True

        @staticmethod
        def status(local: dict[str, int] | None = None) -> dict[str, Any]:
            assert local == {"recipes": 2000}
            return {"configured": True, "connected": True, "recipes": 2000}

        @staticmethod
        def graph(query: str, recipe_limit: int, edge_limit: int) -> dict[str, Any]:
            assert (query, recipe_limit, edge_limit) == ("测试", 10, 50)
            return payload

    monkeypatch.setattr(api_module, "knowledge_graph", StubGraph())
    client = TestClient(api_module.app)

    assert client.get("/api/v1/knowledge-graph/status").json()["recipes"] == 2000
    response = client.get(
        "/api/v1/knowledge-graph",
        params={"query": "测试", "recipe_limit": 10, "edge_limit": 50},
    )
    assert response.status_code == 200
    assert response.json() == payload
    profile_response = client.get(
        "/api/v1/knowledge-graph/profiles",
        params={"query": "高血压", "profile_limit": 8, "edge_limit": 60},
    )
    assert profile_response.status_code == 404
    assert client.post("/api/v1/knowledge-graph/sync").status_code == 404
