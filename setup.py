import os

from setuptools import find_packages, setup

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# allow setup.py to be run from any path
os.chdir(BASE_DIR)

# get README
with open(os.path.join(BASE_DIR, "README.md")) as f:
    long_description = f.read()

setup(
    name="django-db-purge",
    version="2.2.0",
    packages=find_packages(exclude=["tests", "tests.*"]),
    description=(
        "Guarded row deletion for Django: an MCP server for AI agents, plus "
        "scheduled purging by age."
    ),
    long_description_content_type="text/markdown",
    long_description=long_description,
    python_requires=">=3.10",
    install_requires=["Django>=5.2"],
    extras_require={
        "mcp": ["fastmcp>=4,<5"],
        "otel": ["opentelemetry-api>=1.20,<2"],
    },
    url="https://github.com/topunix/django-db-purge",
    author="topunix",
    author_email="833824+topunix@users.noreply.github.com",
    license="MIT",
    classifiers=[
        "Environment :: Web Environment",
        "Framework :: Django",
        "Framework :: Django :: 5.2",
        "Framework :: Django :: 6.0",
        "Framework :: Django :: 6.1",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3 :: Only",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: 3.14",
        "Topic :: Internet :: WWW/HTTP",
    ],
)
