from pathlib import Path


RUN_SCRIPTS = [
    "scripts/run_collection.sh",
    "scripts/run_dashboard.sh",
    "scripts/run_demo.sh",
    "scripts/run_observer.sh",
]


def test_run_scripts_enter_project_root_before_using_relative_paths():
    for script_name in RUN_SCRIPTS:
        script = Path(script_name).read_text()

        assert 'ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"' in script
        assert 'cd "$ROOT_DIR"' in script
