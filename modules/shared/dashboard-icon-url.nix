# Dashboard Icons MCP catalog checked 2026-09-24. Absolute URLs work in both
# Homepage and Authentik; Homepage-only shorthand does not work in Authentik.
icon:
if icon == null then
  ""
else if builtins.match "https?://.*" icon != null then
  icon
else
  "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/${icon}"
