# Safety-First Hybrid RAG

先做硬约束预过滤，再用中文二元字符 BM25 风格 IDF 词法分和 Jaccard 稠密离线后备分融合。在线 embedding/rerank 通过环境变量扩展，索引应在初始化时生成而非每次请求重算。

