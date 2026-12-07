"""Check the Compose HTTP listener against its configured public HTTPS origin."""
import argparse

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http-origin", required=True)
    parser.add_argument("--https-origin", required=True)
    args = parser.parse_args()
    request_target = "/login?from=redirect-check"
    expected = args.https_origin + request_target
    with httpx.Client(base_url=args.http_origin, follow_redirects=False, trust_env=False) as client:
        for headers in ({}, {"Host": "cadence-redirect-check.test"}):
            response = client.get(request_target, headers=headers)
            assert response.status_code == 301, response.status_code
            assert response.headers.get("location") == expected, response.headers.get("location")
        assert client.get("/nginx_health").status_code == 200
    print(f"HTTP redirects to {expected} for both request hosts")


if __name__ == "__main__":
    main()
