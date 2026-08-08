from __future__ import annotations

import re
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).parents[2]
DOCUMENTS = (
    "README.md",
    "README.zh-CN.md",
    "docs/architecture.md",
    "docs/project-technical-reference.md",
    "docs/user-manual.md",
    "docs/synthetic-data-card.md",
    "docs/development-history.md",
    "docs/server-deployment.md",
    "docs/single-vm-deployment.md",
)


def read(path: str) -> str:
    return (REPOSITORY_ROOT / path).read_text(encoding="utf-8")


def test_primary_documents_describe_the_llm_first_runtime_boundary() -> None:
    documents = "\n".join(
        read(path)
        for path in (
            "README.md",
            "README.zh-CN.md",
            "docs/architecture.md",
            "docs/project-technical-reference.md",
            "docs/user-manual.md",
        )
    )

    for required in (
        "AGENT_POLICY=llm",
        "LLM_REQUIRED=true",
        "needs_human",
        "experimentops_runbooks",
        "model_decisions",
    ):
        assert required in documents

    for obsolete in (
        "default policy is `heuristic`",
        "默认策略为 `heuristic`",
        "falls back to the heuristic policy",
        "自动回退到启发式策略",
        "固定五步",
    ):
        assert obsolete not in documents


def test_single_vm_runbook_orders_the_production_boot_sequence() -> None:
    runbook = read("docs/single-vm-deployment.md")
    ordered_markers = [
        "### 9.2 打包并生成校验值",
        "### 9.7 配置生产密钥和 LLM-first 环境",
        "### 9.9 只启动中间件",
        "### 9.10 执行数据库 migration",
        "### 9.11 离线构建 Runbook 索引",
        "### 9.12 独立校验 Runbook alias",
        "### 9.13 启动 API、Worker 和 Nginx",
        "### 9.14 执行 readiness 验收",
        "### 9.15 从宿主机访问",
        "### 9.16 验收 LLM 调查闭环",
    ]
    positions = [runbook.index(marker) for marker in ordered_markers]

    assert positions == sorted(positions)
    for command in (
        "docker compose --env-file",
        "up -d mysql redis minio minio-init qdrant",
        "run --rm migrate",
        "python -m app.commands.index_runbooks",
        "/collections/experimentops_runbooks",
        "up -d runtime-api worker gateway",
        "curl -fsS http://127.0.0.1/readyz",
        "/api/v1/alerts/$ALERT_ID/investigations",
    ):
        assert command in runbook


def test_single_vm_templates_select_required_llm_and_runbook_dependencies() -> None:
    environment = read("deploy/single-vm/env.example")
    compose = read("deploy/single-vm/compose.yml")

    for expected in (
        "AGENT_POLICY=llm",
        "LLM_REQUIRED=true",
        "RUNBOOK_REQUIRED=true",
        "RUNBOOK_ALIAS=experimentops_runbooks",
    ):
        assert expected in environment

    for expected in (
        "AGENT_POLICY: ${AGENT_POLICY:-llm}",
        "LLM_REQUIRED: ${LLM_REQUIRED:-true}",
        "RUNBOOK_REQUIRED: ${RUNBOOK_REQUIRED:-true}",
        "RUNBOOK_ALIAS: ${RUNBOOK_ALIAS:-experimentops_runbooks}",
    ):
        assert expected in compose


def test_documentation_relative_links_resolve() -> None:
    missing: list[str] = []
    for relative_path in DOCUMENTS:
        document_path = REPOSITORY_ROOT / relative_path
        for target in re.findall(r"(?<!!)\[[^]]+\]\(([^)]+)\)", read(relative_path)):
            target = target.split("#", 1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = (document_path.parent / target).resolve()
            if not resolved.exists():
                missing.append(f"{relative_path}: {target}")

    assert missing == []
