"""Read saved recipes through Tandoor's scoped REST API."""

from pathlib import Path
from typing import Any

import requests

from .common import INVALID, ToolError


class Tandoor:
    def __init__(self, url: str, token_file: Path, public_url: str):
        self.url = url
        self.token_file = token_file
        self.public_url = public_url

    def _get(self, recipe_path: str, **params: Any) -> dict[str, Any]:
        try:
            token = self.token_file.read_text().strip()
        except OSError:
            token = ""
        if not token:
            raise ToolError("Tandoor is waiting for a read-only API token.")
        try:
            response = requests.get(
                f"{self.url}/api/recipe/{recipe_path}",
                params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=15,
                allow_redirects=False,
            )
            if response.status_code in (401, 403):
                raise ToolError("Tandoor denied recipe access. Check the API token and its active space.")
            if response.status_code == 404:
                raise ToolError("Recipe not found.")
            if response.status_code != 200:
                raise ToolError(f"Tandoor returned HTTP {response.status_code}.")
            return response.json()
        except (requests.RequestException, ValueError):
            raise ToolError("Tandoor did not return a recipe response.") from None

    def _summary(self, recipe: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": recipe["id"],
            "name": recipe["name"],
            "description": recipe["description"],
            "servings": recipe["servings"],
            "url": f"{self.public_url}/view/recipe/{recipe['id']}",
        }

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 25:
            raise ToolError("Recipe search limit must be between 1 and 25.", code=INVALID)
        page = self._get("", query=query, page_size=limit)
        return [self._summary(recipe) for recipe in page["results"][:limit]]

    def read(self, recipe_id: int) -> dict[str, Any]:
        if recipe_id < 1:
            raise ToolError("A recipe ID must be positive.", code=INVALID)
        recipe = self._get(f"{recipe_id}/")
        steps = [
            {
                "instruction": step["instruction"],
                "ingredients": [
                    {
                        "food": (ingredient.get("food") or {}).get("name"),
                        "amount": ingredient.get("amount"),
                        "unit": (ingredient.get("unit") or {}).get("name"),
                        "note": ingredient.get("note"),
                    }
                    for ingredient in step["ingredients"]
                ],
            }
            for step in recipe["steps"]
        ]
        return {**self._summary(recipe), "steps": steps}
