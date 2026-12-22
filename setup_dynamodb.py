"""
Explicit AWS DynamoDB Setup Script for ColdChain Guard

Nothing in this project creates AWS resources automatically.
Run this script yourself when you are ready:

  1. Check connection only (read-only, zero cost):
       python setup_dynamodb.py --check

  2. Create the 4 DynamoDB tables (asks for confirmation first):
       python setup_dynamodb.py --create-tables
"""

import argparse
import sys

from dotenv import load_dotenv

load_dotenv()

import dynamodb_db  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Check or create ColdChain Guard DynamoDB tables.")
    parser.add_argument("--check", action="store_true", help="Check connection and list tables (read-only).")
    parser.add_argument(
        "--create-tables",
        action="store_true",
        help="Create the 4 DynamoDB tables (PAY_PER_REQUEST billing).",
    )
    parser.add_argument("--yes", action="store_true", help="Skip the interactive confirmation prompt.")
    args = parser.parse_args()

    if not args.check and not args.create_tables:
        parser.print_help()
        sys.exit(0)

    try:
        status = dynamodb_db.check_connection()
    except Exception as exc:
        print(f"ERROR: Could not connect to DynamoDB: {exc}")
        print("Check AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION (or DYNAMODB_ENDPOINT_URL).")
        sys.exit(1)

    print(f"Connected to DynamoDB ({status['endpoint_url']}) in region '{status['region']}'.")
    print(f"  Present tables: {status['present_tables'] or 'None'}")
    print(f"  Missing tables: {status['missing_tables'] or 'None'}")

    if args.create_tables:
        if not status["missing_tables"]:
            print("All 4 tables already exist. Nothing to create.")
            return

        if not args.yes:
            print("\nThis will create these PAY_PER_REQUEST DynamoDB tables:")
            for name in status["missing_tables"]:
                print(f"  - {name}")
            answer = input("\nProceed? (type 'yes' to confirm): ").strip().lower()
            if answer != "yes":
                print("Cancelled. No AWS resources were created.")
                return

        result = dynamodb_db.create_tables()
        print(f"Created tables: {result['created'] or 'None'}")
        print(f"Skipped existing: {result['skipped'] or 'None'}")


if __name__ == "__main__":
    main()
