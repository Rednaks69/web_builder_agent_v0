"""Vérifie les appels Docker avec un faux client (sans démon Docker).
Lancement : cd backend && python tests/test_docker.py"""
import os
import pathlib
import sys
import tempfile
import types

import docker

TMP = tempfile.mkdtemp()
os.environ.update(API_KEY="k" * 32, DATA_DIR=f"{TMP}/data", NGINX_SITES_DIR=f"{TMP}/data/nginx")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config, siteops  # noqa: E402

log = []  # journal ordonné des appels


class FakeContainer:
    def __init__(self, name, labels=None):
        self.name, self.labels, self.status = name, labels or {}, "running"
        self.attrs = {"State": {"ExitCode": 0}}

    def reload(self): pass
    def logs(self, **kw): return b"log"
    def remove(self, force=False): log.append(("remove", self.name))


class FakeImage:
    def __init__(self, tag): self.src = tag
    def tag(self, repo, tag="latest"): log.append(("retag", self.src, f"{repo}:{tag}"))


class FakeImages:
    fail_build = False

    def build(self, path, tag, **kw):
        log.append(("build", tag))
        if self.fail_build:
            raise docker.errors.BuildError("boom", iter([{"stream": "Step 1"}, {"error": "npm ERR! missing script: build"}]))

    def get(self, tag): return FakeImage(tag)
    def list(self): return []
    def remove(self, *a, **k): pass


class FakeContainers:
    def __init__(self): self.runs = []

    def run(self, image, **kw):
        self.runs.append((image, kw))
        log.append(("run", kw["name"]))
        return FakeContainer(kw["name"], kw.get("labels"))

    def list(self, **kw): return []


class FakeClient:
    def __init__(self): self.containers, self.images = FakeContainers(), FakeImages()


fake = FakeClient()
siteops._client = fake  # type: ignore[assignment]

# ---------- build : erreur lisible ----------
fake.images.fail_build = True
ok, err = siteops.build_candidate("abcdef12-x", 1, "static", {"index.html": "<html></html>"})
assert not ok and "npm ERR! missing script: build" in err and "image web" in err, err
fake.images.fail_build = False
ok, err = siteops.build_candidate("abcdef12-x", 1, "fullstack", {"frontend/app/page.tsx": "x", "backend/main.py": "x"})
assert ok and [e for e in log if e[0] == "build"][-2:] == [("build", "sbx-abcdef12-1-web:latest"), ("build", "sbx-abcdef12-1-api:latest")], log

# ---------- sandbox : options de sécurité ----------
probes = []


def fake_wait(url, containers, timeout, check, headers=None):
    probes.append((url, headers))
    log.append(("probe", url))
    return True, ""


siteops._wait_http = fake_wait
log.clear()
ok, _ = siteops.run_candidate("abcdef12-x", 3, "fullstack")
assert ok
assert [u for u, _ in probes] == ["http://sbx-abcdef12-3-web:3000/", "http://sbx-abcdef12-3-api:8000/api/health"], probes
for image, kw in fake.containers.runs:
    assert kw["network"] == config.SANDBOX_NETWORK, kw          # réseau interne, sans internet
    assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"], kw
    assert kw["pids_limit"] == config.CONTAINER_PIDS and kw["mem_limit"] == config.CONTAINER_MEM, kw
    assert not kw.get("volumes") and not kw.get("restart_policy"), kw   # pas de montage hôte, pas de redémarrage
    assert "privileged" not in kw and "ports" not in kw and "network_mode" not in kw, kw
assert fake.containers.runs[1][1]["tmpfs"]["/data"].endswith("mode=1777")   # /data inscriptible en sandbox

# ---------- déploiement : nginx AVANT la sonde, sonde via l'edge ----------
applied, removed_conf = [], []
siteops.apply_conf = lambda name, content: (applied.append(name) or log.append(("nginx", name)) or True, "")
siteops.remove_conf = lambda name: (removed_conf.append(name), log.append(("rm_conf", name)))
probes.clear(); log.clear(); fake.containers.runs.clear()
ok, err, url = siteops.deploy_candidate("abcdef12-x", 3, "fullstack", "blog")
assert ok and url == f"http://blog.{config.BASE_DOMAIN}:{config.EDGE_PORT}", (ok, err, url)
order = [e[0] for e in log]
assert order.index("nginx") < order.index("probe"), order   # nginx d'abord, puis sonde via l'edge
assert order.index("retag") < order.index("run") and [e for e in log if e[0] == "retag"] == [
    ("retag", "sbx-abcdef12-3-web:latest", "site-blog-web:latest"),
    ("retag", "sbx-abcdef12-3-api:latest", "site-blog-api:latest"),
], log
assert all(h == {"Host": f"blog.{config.BASE_DOMAIN}"} for _, h in probes), probes        # sonde via l'edge, hôte du site
assert all(u.startswith(f"http://{config.EDGE_HOST}") for u, _ in probes), probes
runs = {kw["name"]: kw for _, kw in fake.containers.runs}
assert set(runs) == {"site-blog-web", "site-blog-api"}
assert all(kw["network"] == config.SITES_NETWORK and kw["restart_policy"] == {"Name": "unless-stopped"} for kw in runs.values())
assert runs["site-blog-api"]["volumes"] == {"site-blog-data": {"bind": "/data", "mode": "rw"}}   # volume nommé, jamais un chemin hôte
assert not runs["site-blog-web"]["volumes"]
assert all(kw["cap_drop"] == ["ALL"] for kw in runs.values())

# ---------- déploiement : échec de la sonde => nettoyage complet ----------
siteops._wait_http = lambda *a, **k: (False, "HTTP 502")
log.clear(); removed_conf.clear()
ok, err, url = siteops.deploy_candidate("abcdef12-x", 3, "static", "oups")
assert not ok and "HTTP 502" in err and url == "", (ok, err)
assert ("remove", "site-oups-web") in log and removed_conf == ["oups"], (log, removed_conf)

print("TESTS DOCKER : OK")
