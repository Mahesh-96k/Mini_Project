import os
import re
import sqlite3

APP_PATH = r"C:\Users\Dell\Desktop\vscode\Mini_Project\app.py"
DB_PATH = r"C:\Users\Dell\Desktop\vscode\Mini_Project\meditrust.db"

with open(APP_PATH, "r", encoding="utf-8") as f:
    content = f.read()

# Get DB tables and columns
conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()
tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
db_schema = {}
for t in tables:
    cols = [c[1] for c in cur.execute(f"PRAGMA table_info({t})").fetchall()]
    db_schema[t] = cols

print("=== DB SCHEMA ===")
for t, cols in sorted(db_schema.items()):
    print(f"{t}: {', '.join(cols)}")

# Split content into functions with routes
pattern = r"(@app\.route\([^)]+\)[\s\S]*?def\s+([a-zA-Z0-9_]+)\([^)]*\):[\s\S]*?)(?=@app\.route|\nclass |\Z)"
routes = re.findall(pattern, content)

print(f"\nTotal routes found: {len(routes)}")

relevant_keywords = ["dashboard", "analyse", "document", "health", "stat", "export", "my_"]

for block, func_name in routes:
    if any(k in func_name.lower() or k in block.lower() for k in relevant_keywords):
        route_matches = re.findall(r"@app\.route\(\"([^\"]+)\"", block)
        print(f"\nRoute func: {func_name} -> {route_matches}")
        
        # Extract SQL queries inside cursor.execute
        raw_queries = re.findall(r"cursor\.execute\s*\(\s*([\"\"\"|'''|\"|'][\s\S]*?[\"\"\"|'''|\"|'])\s*[,|\)]", block)
        for rq in raw_queries:
            clean_q = re.sub(r"\s+", " ", rq.strip("\"' \n\t"))
            if any(w in clean_q.upper() for w in ["SELECT", "INSERT", "UPDATE", "DELETE"]):
                print(f"  SQL: {clean_q}")
