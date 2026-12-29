"""Stand in for a model without cost. It returns the untouched workbook, which every kept task counts as wrong."""

import json

CODE = "import openpyxl\nopenpyxl.load_workbook('init.xlsx').save('output.xlsx')"
print(json.dumps({"text": f"```python\n{CODE}\n```", "usage": {"cost_usd": 0}}))
