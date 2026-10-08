from pathlib import Path

from app.constraint import ConstraintCompiler, ConstraintConflictDetector
from app.core import RecipeRepository
from app.rag import BM25Retriever, DenseRetriever, ReciprocalRankFusion


def test_constraint_compiler_fast_path_and_conflict():
    profile = {"id": 3, "过敏食材": ["花生"], "特殊人群": ["高血压"]}
    constraints = ConstraintCompiler().compile(profile, "必须有花生，30分钟内，不辣")
    assert {x.type for x in constraints} >= {"ALLERGEN", "INGREDIENT", "TIME_LIMIT", "SPICY", "HEALTH_CONDITION"}
    conflicts = ConstraintConflictDetector().detect(constraints)
    assert conflicts and conflicts[0]["target"] == "花生"


def test_real_bm25_dense_and_rrf(tmp_path: Path):
    repository = RecipeRepository.load()
    bm25 = BM25Retriever(repository)
    assert len(bm25.search("番茄鸡蛋", k=5)) == 5
    dense = DenseRetriever(repository, index_dir=tmp_path)
    assert dense.vectors.shape[0] == len(repository.recipes)
    assert len(dense.search("清淡晚餐", k=5)) == 5
    fused = ReciprocalRankFusion.fuse([bm25.search("鸡蛋", k=5), dense.search("鸡蛋", k=5)])
    assert fused and len({x[0] for x in fused}) == len(fused)
