"""Give an existing account admin rights:  python -m scripts.make_admin you@example.org"""
import sys

from app import db

if __name__ == "__main__":
    db.init()
    email = sys.argv[1].strip().lower()
    if not db.one("SELECT 1 FROM users WHERE email=?", email):
        sys.exit("No account with that email. Sign up on the site first.")
    db.run("UPDATE users SET is_admin=1, verified=1 WHERE email=?", email)
    print("done")
