from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest


REPOSITORY_ROOT = Path(__file__).parents[2]
DEPLOYMENT_ROOT = REPOSITORY_ROOT / "deploy" / "single-vm"


def rendered_compose() -> dict:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is required for Compose contract validation")
    result = subprocess.run(
        [
            docker,
            "compose",
            "--env-file",
            str(DEPLOYMENT_ROOT / "env.example"),
            "-f",
            str(DEPLOYMENT_ROOT / "compose.yml"),
            "config",
            "--format",
            "json",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_single_vm_compose_publishes_only_gateway() -> None:
    config = rendered_compose()
    published = {
        service_name: service.get("ports", [])
        for service_name, service in config["services"].items()
        if service.get("ports")
    }

    assert set(published) == {"gateway"}
    assert published["gateway"] == [
        {
            "mode": "ingress",
            "target": 8080,
            "published": "80",
            "protocol": "tcp",
            "host_ip": "192.168.56.10",
        }
    ]


def test_single_vm_networks_and_runtime_flags_match_security_boundary() -> None:
    services = rendered_compose()["services"]

    assert "edge" in services["runtime-api"]["networks"]
    assert "edge" not in services["worker"]["networks"]
    assert set(services["mysql"]["networks"]) == {"backend"}
    assert set(services["redis"]["networks"]) == {"backend"}
    assert services["runtime-api"]["environment"]["DEMO_MODE"] == "false"
    assert services["runtime-api"]["environment"]["SYNTHETIC_SEED_ON_START"] == "true"


def test_nginx_preserves_sse_and_hides_metrics() -> None:
    nginx = (DEPLOYMENT_ROOT / "nginx.conf").read_text(encoding="utf-8")

    assert "location ~ ^/api/v1/investigations/[^/]+/events$" in nginx
    assert "proxy_buffering off;" in nginx
    assert "proxy_cache off;" in nginx
    assert "proxy_read_timeout 300s;" in nginx
    assert "location = /metrics" in nginx
    assert "return 404;" in nginx


def test_operations_scripts_prefer_persistent_config_and_avoid_volume_deletion() -> None:
    scripts = {
        path.name: path.read_text(encoding="utf-8")
        for path in (DEPLOYMENT_ROOT / "scripts").glob("*.sh")
    }

    assert scripts
    assert all("/etc/experimentops/single-vm.env" in content for content in scripts.values())
    assert "gateway nginx -t" in scripts["deploy.sh"]
    assert "MODEL_DIR" in scripts["deploy.sh"]
    assert "/var/backups/experimentops" in scripts["backup-mysql.sh"]
    assert "down -v" not in "\n".join(scripts.values())
    assert "--single-transaction" in scripts["backup-mysql.sh"]
    assert "gzip -9" in scripts["backup-mysql.sh"]


def test_host_check_and_runbook_cover_access_and_end_to_end_acceptance() -> None:
    host_check = (DEPLOYMENT_ROOT / "host-check.ps1").read_text(encoding="utf-8")
    runbook = (REPOSITORY_ROOT / "docs" / "single-vm-deployment.md").read_text(encoding="utf-8")

    assert "@(3306, 6379, 9000, 6333)" in host_check
    assert '"$BaseUrl/healthz"' in host_check
    assert '"$BaseUrl/readyz"' in host_check
    ordered_sections = [
        "### 9.1 在宿主机冻结并验证发布版本",
        "### 9.2 生成带版本号和校验值的发布包",
        "### 9.5 把发布包传输并校验到 VM",
        "### 9.9 构建镜像并启动完整服务栈",
        "### 9.11 配置 Windows 名称解析并执行宿主机验收",
        "### 9.12 完成登录、Agent、审批和恢复验证闭环",
        "### 9.13 验收 SSE 及断线续传",
        "### 9.15 创建并核验 MySQL 备份",
    ]
    positions = [runbook.index(section) for section in ordered_sections]

    assert positions == sorted(positions)
    assert "/etc/experimentops/single-vm.env" in runbook
    assert "/opt/experimentops/shared/models" in runbook
    assert "/var/backups/experimentops" in runbook
    assert "action_executed" in runbook
    assert "recovery_verified" in runbook
