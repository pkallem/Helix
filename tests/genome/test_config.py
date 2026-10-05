from genome_kit import edge, edges

FILES = {
    "pyproject.toml": '[project]\nname = "x"\ndependencies = ["PyYAML>=6", "requests[socks]==2.1; python_version>\'3\'"]\n[project.optional-dependencies]\ndev = ["pytest"]\n[project.scripts]\nx = "x.cli:main"\n',
    "src/x/__init__.py": "",
    "src/x/cli.py": "import yaml\ndef main(): ...\n",
    "requirements-dev.txt": "# c\n-r base.txt\nruff==0.1  # pin\n",
    "Dockerfile": "FROM python:3.12-slim AS build\nENV TOKEN=supersecret MODE=x\nRUN a \\\n  && b\n\nFROM build\nCOPY --from=build /a /b\nEXPOSE 80\n",
    "docker-compose.yml": "services:\n  db:\n    image: postgres:16\n    environment:\n      POSTGRES_PASSWORD: hunter2hunter2\n  web:\n    build: .\n    depends_on: [db]\n    environment:\n      - DATABASE_URL=postgres://u:pw@db/x\n    ports: ['${PORT:-80}:80']\n",
    ".github/workflows/ci.yml": "on: push\njobs:\n  lint:\n    runs-on: x\n    steps: [{uses: actions/checkout@v4}]\n  test:\n    needs: lint\n    runs-on: x\n    steps:\n      - run: pytest\n        env:\n          KEY: ${{ secrets.DEPLOY_KEY }}\n",
    ".env.example": "# c\nDATABASE_URL=postgres://user:examplepass@h/db\nexport PORT=80\n",
    ".env": "REAL=donotreadme\n",
    "schema.prisma": 'datasource db {\n url = env("DATABASE_URL")\n}\nmodel User {\n  id Int @id\n  name String?\n  @@map("users")\n}\n',
}


def test_config_files(repo):
    s = repo.commit(FILES)
    assert not s.errors, s.errors
    assert edge(s, "pyproject.toml", "package:pyyaml", "depends_on").attrs["version"] == ">=6"
    assert s.nodes["package:requests"].value == "==2.1"
    edge(s, "src/x/cli.py", "package:pyyaml", "imports")
    edge(s, "pyproject.toml::scripts.x", "src/x/cli.py::main", "references")
    edge(s, "requirements-dev.txt", "package:ruff", "depends_on")
    edge(s, "Dockerfile::stage.1", "Dockerfile::stage.build", "depends_on")
    assert (s.nodes["Dockerfile::stage.1"].start_line, s.nodes["Dockerfile::stage.1"].end_line) == (6, 9)
    edge(s, "docker-compose.yml::services.web", "docker-compose.yml::services.db", "depends_on")
    edge(s, "docker-compose.yml::services.web", "config:DATABASE_URL", "reads_config")
    edge(s, "docker-compose.yml::services.web", "config:PORT", "reads_config")
    edge(s, ".github/workflows/ci.yml::jobs.test", ".github/workflows/ci.yml::jobs.lint", "depends_on")
    edge(s, ".github/workflows/ci.yml::jobs.test", "config:DEPLOY_KEY", "reads_config")
    assert ".env.example" in s.nodes["config:DATABASE_URL"].attrs["declared_in"]
    assert s.nodes["schema.prisma::User"].fields == {"id": "Int @id", "name": "String?"} and "table:users" in s.nodes


def test_no_secret_value_is_stored(repo):
    s = repo.commit(FILES)
    dump = s.model_dump_json() + "".join(str(r) for r in repo.store._db.execute("select value from cache"))
    for secret in ("supersecret", "hunter2", "examplepass", "donotreadme", "u:pw@"):
        assert secret not in dump
    assert "config:REAL" not in s.nodes


def test_broken_config_is_an_error_not_a_failure(repo):
    s = repo.commit({"package.json": "{", "docker-compose.yml": "a: [", "pyproject.toml": "= 1", "tsconfig.json": "[1]", "a.py": "x = 1\n",
                     ".github/workflows/a.yml": "- 1\n", "compose.yaml": "services: [1]\n"})  # fmt: skip
    assert {"package.json", "docker-compose.yml", "pyproject.toml"} <= set(s.errors) and "a.py::x" in s.nodes
    assert not edges(s, "depends_on")
