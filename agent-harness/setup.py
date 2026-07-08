"""Setup for cli-anything-xianyu-super-butler.

Uses PEP 420 namespace packages under the shared ``cli_anything`` namespace so
this CLI coexists with other cli-anything CLIs in the same environment.
``cli_anything/`` has NO __init__.py (namespace); the sub-package does.
"""

from setuptools import setup, find_namespace_packages

setup(
    name="cli-anything-xianyu-super-butler",
    version="1.0.0",
    description="Stateful CLI + REPL harness for 闲鱼超级管家 (Xianyu Super Butler)",
    long_description=(
        "A cli-anything harness that drives the real Xianyu auto-reply/"
        "management server: its FastAPI HTTP API, its SQLite database, and "
        "global_config.yml. Reads default to the local DB; mutations use the "
        "running server. Every command supports --json."
    ),
    long_description_content_type="text/markdown",
    author="cli-anything contributors",
    license="MIT",
    python_requires=">=3.10",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    package_data={
        "cli_anything.xianyu_super_butler": [
            "skills/*.md",
            "README.md",
            "tests/*.md",
        ],
    },
    include_package_data=True,
    install_requires=[
        "click>=8.0.0",
        "prompt-toolkit>=3.0.0",
        "requests>=2.31.0",
        "PyYAML>=6.0",
    ],
    entry_points={
        "console_scripts": [
            "cli-anything-xianyu-super-butler="
            "cli_anything.xianyu_super_butler.xianyu_super_butler_cli:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: 3.14",
        "License :: OSI Approved :: MIT License",
        "Environment :: Console",
    ],
)
