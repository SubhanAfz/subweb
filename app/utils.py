# pylint: disable=cyclic-import,R0401
"""Utility functions for project management in the application."""

from functools import lru_cache
import json
import os
from flask import current_app


def get_project_from_filename(filename, projects):
    """
    Retrieve a project based on its download link derived from the filename.

    Args:
        filename (str): The filename to match against project download links.
        projects (dict): A dictionary of projects where each project is a dict
                         with a 'download_link' key.

    Returns:
        dict or None: The matching project if found; otherwise, None.
    """
    for project in projects.values():
        if project.get("download_link") == f"/download/{filename}":
            return project
    return None


@lru_cache(maxsize=8)
def _read_projects_file(path: str, mtime_ns: int, size: int):
    """Read and parse a projects JSON file, cached by path and file metadata."""
    del mtime_ns, size
    with open(path, "r", encoding="utf-8") as data:
        return json.load(data)


def load_projects():
    """
    Load projects from a JSON file specified in the Flask application configuration.

    The JSON file path is read from current_app.config["PROJECTS_JSON_FILE"].

    Returns:
        dict: The loaded JSON data as a Python dictionary.
    """
    config_file = current_app.config.get("PROJECTS_JSON_FILE")
    stat_result = os.stat(config_file)
    return _read_projects_file(
        config_file, stat_result.st_mtime_ns, stat_result.st_size
    )
