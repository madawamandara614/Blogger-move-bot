"""
One-time helper script to generate your BLOGGER_REFRESH_TOKEN for GitHub Actions Secrets.

Steps:
1. Go to Google Cloud Console -> APIs & Services -> Library -> Enable "Blogger API v3".
2. Go to Credentials -> Create OAuth 2.0 Client ID (Desktop App) -> Download JSON as "client_secret.json" in this folder.
3. Run:
       pip install google-auth-oauthlib
       python get_blogger_refresh_token.py
4. Log in with the Google account that owns your Blogger site.
5. Copy the printed BLOGGER_REFRESH_TOKEN into GitHub Repository -> Settings -> Secrets -> Actions!
"""

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/blogger"]


def main():
    flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    print("\n" + "=" * 60)
    print("Copy these into your GitHub Actions Secrets:")
    print("=" * 60)
    print(f"BLOGGER_CLIENT_ID     = {creds.client_id}")
    print(f"BLOGGER_CLIENT_SECRET = {creds.client_secret}")
    print(f"BLOGGER_REFRESH_TOKEN = {creds.refresh_token}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
