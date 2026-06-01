#!/usr/bin/env python3
"""athena_query.py — submit a SQL query to Athena, wait for it, print results.

Usage:
    echo "SELECT ..." | python3 ingestion/athena_query.py
"""

import os
import sys
import time

import boto3

BUCKET = os.environ["AIRCAST_S3_BUCKET"]
DATABASE = os.environ.get("GLUE_DATABASE", "aircast")
REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-2")
RESULT_LOC = f"s3://{BUCKET}/athena-results/"

athena = boto3.client("athena", region_name=REGION)


def run(sql: str) -> None:
    """Submit a query, poll until done, print scan stats + results."""
    start = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": DATABASE},
        ResultConfiguration={"OutputLocation": RESULT_LOC},
    )
    qid = start["QueryExecutionId"]
    print(f"Query ID: {qid}")

    # Poll until terminal state
    while True:
        time.sleep(0.5)
        exec_info = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = exec_info["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            reason = exec_info["Status"].get("StateChangeReason", "")
            sys.exit(f"❌ Query {state}: {reason}")

    # Stats
    stats = exec_info.get("Statistics", {})
    scanned = stats.get("DataScannedInBytes", 0)
    runtime = stats.get("EngineExecutionTimeInMillis", 0)
    print(f"Scanned: {scanned:,} bytes  |  Runtime: {runtime} ms")

    # Pull all rows (paginated for safety)
    paginator = athena.get_paginator("get_query_results")
    rows_out = []
    for page in paginator.paginate(QueryExecutionId=qid):
        for row in page["ResultSet"]["Rows"]:
            rows_out.append([c.get("VarCharValue", "") for c in row["Data"]])

    if not rows_out:
        print("(no rows)")
        return

    # Pretty-print as a left-aligned table
    header, *body = rows_out
    widths = [max(len(str(r[i])) for r in rows_out) for i in range(len(header))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)

    print()
    print(fmt.format(*header))
    print("  ".join("-" * w for w in widths))
    for r in body:
        print(fmt.format(*r))


if __name__ == "__main__":
    sql = sys.stdin.read() if not sys.stdin.isatty() else " ".join(sys.argv[1:])
    if not sql.strip():
        sys.exit("Usage: echo 'SELECT ...' | python3 ingestion/athena_query.py")
    run(sql)