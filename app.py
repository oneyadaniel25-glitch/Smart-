
from flask import flash
from datetime import datetime, timezone
import os, re, sqlite3, secrets, time
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, request, redirect, url_for, session, flash, render_template, abort, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "smart.db")
UPLOAD_DIR = os.path.join(APP_DIR, "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SMART_SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR
ALLOWED = {"png", "jpg", "jpeg", "gif", "webp", "mp4", "webm"}
LAUNCH_TIME = os.environ.get("SMART_LAUNCH_TIME", "")  # set once at deployment, ISO format
OWNER_USERNAME = os.environ.get("SMART_OWNER_USERNAME", "smartowner")

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            bio TEXT DEFAULT '',
            is_admin INTEGER DEFAULT 0,
            verified INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS follows (
            follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            followed_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            PRIMARY KEY (follower_id, followed_id),
            CHECK (follower_id != followed_id)
        );
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT DEFAULT '',
            media TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS likes (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            PRIMARY KEY(user_id, post_id)
        );
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            media TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            CHECK(sender_id != recipient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_messages_pair ON messages(sender_id, recipient_id, id);
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            detail TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            is_read INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS premium_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            interest TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT DEFAULT 'open'
        );
        """)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
        if "profile_photo" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN profile_photo TEXT DEFAULT ''")

# Create the official account if it doesn't exist.
        row = con.execute("SELECT id FROM users WHERE username='smart_official'").fetchone()
        if not row:
            con.execute(
                "INSERT INTO users(username,password_hash,bio,is_admin,created_at) VALUES(?,?,?,?,?)",
                ("smart_official", generate_password_hash(secrets.token_urlsafe(24)),
                 "Official SMART updates", 0, datetime.now(timezone.utc).isoformat())
            )

@app.context_processor
def inject_navigation():
    uid = session.get("user_id")
    if not uid:
        return {"current_username": None, "current_is_admin": False, "unread_notifications": 0}
    with db() as con:
        user = con.execute("SELECT username,is_admin FROM users WHERE id=?", (uid,)).fetchone()
        unread = con.execute("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND is_read=0", (uid,)).fetchone()["n"]
    return {
        "current_username": user["username"] if user else None,
        "current_is_admin": bool(user["is_admin"]) if user else False,
        "unread_notifications": unread
    }

def add_notification(con, user_id, actor_id, kind, detail=""):
    if user_id and actor_id and user_id != actor_id:
        con.execute(
            "INSERT INTO notifications(user_id,actor_id,kind,detail,created_at) VALUES(?,?,?,?,?)",
            (user_id, actor_id, kind, detail[:160], datetime.now(timezone.utc).isoformat())
        )

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        with db() as con:
            u = con.execute("SELECT is_admin FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not u or not u["is_admin"]:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper

def allowed_file(name):
    return "." in name and name.rsplit(".", 1)[1].lower() in ALLOWED

def save_upload(file):
    if not file or not file.filename:
        return ""
    if not allowed_file(file.filename):
        raise ValueError("That file type is not allowed.")
    ext = file.filename.rsplit(".", 1)[1].lower()
    # Random server-generated name; never trust the original path/name.
    name = secrets.token_hex(16) + "." + ext
    file.save(os.path.join(UPLOAD_DIR, name))
    return name

def user_row(user_id):
    with db() as con:
        return con.execute("SELECT id,username,bio,verified,is_admin FROM users WHERE id=?", (user_id,)).fetchone()

def refresh_verification(con):
    # This rule counts distinct real registered followers during the first 21 days.
    if not LAUNCH_TIME:
        return
    try:
        launch = datetime.fromisoformat(LAUNCH_TIME.replace("Z", "+00:00"))
        if launch.tzinfo is None:
            launch = launch.replace(tzinfo=timezone.utc)
    except ValueError:
        return
    if datetime.now(timezone.utc) > launch + timedelta(days=21):
        return
    rows = con.execute("""
        SELECT u.id, COUNT(f.follower_id) AS n
        FROM users u LEFT JOIN follows f ON f.followed_id=u.id
        GROUP BY u.id
    """).fetchall()
    for r in rows:
        if r["n"] >= 1000:
            con.execute("UPDATE users SET verified=1 WHERE id=?", (r["id"],))

@app.route("/")
def home():
    if not session.get("user_id"):
        return render_template("welcome.html")
    return redirect(url_for("feed"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[a-z0-9_]{3,20}", username):
            flash("Username must be 3–20 characters: letters, numbers or underscores.")
            return redirect(url_for("register"))
        if len(password) < 10:
            flash("Use a password with at least 10 characters.")
            return redirect(url_for("register"))
        if username in {"smart_official", "admin", "administrator"}:
            flash("That username is reserved.")
            return redirect(url_for("register"))
        now = datetime.now(timezone.utc).isoformat()
        try:
            with db() as con:
                cur = con.execute(
                    "INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                    (username, generate_password_hash(password), now)
                )
                uid = cur.lastrowid
                official = con.execute("SELECT id FROM users WHERE username='smart_official'").fetchone()
                if official:
                    con.execute("INSERT OR IGNORE INTO follows VALUES(?,?,?)", (uid, official["id"], now))
                # Owner admin is granted only to the configured bootstrap username.
                if username == OWNER_USERNAME:
                    con.execute("UPDATE users SET is_admin=1 WHERE id=?", (uid,))
            session.clear()
            session["user_id"] = uid
            flash("Welcome to SMART. You are now following @smart_official.")
            return redirect(url_for("feed"))
        except sqlite3.IntegrityError:
            flash("That username is already taken.")
            return redirect(url_for("register"))
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identifier = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        with db() as con:
            # The configured owner account can only use its username.
            if identifier == OWNER_USERNAME.lower():
                u = con.execute(
                    "SELECT * FROM users WHERE username=?",
                    (OWNER_USERNAME,)
                ).fetchone()
            else:
                u = con.execute("""
                    SELECT * FROM users
                    WHERE lower(username)=?
                       OR lower(email)=?
                       OR phone=?
                    LIMIT 1
                """, (identifier, identifier, identifier)).fetchone()

            if u and check_password_hash(u["password_hash"], password):
                session.clear()
                session["user_id"] = u["id"]
                con.execute(
                    "INSERT INTO login_history(user_id,signed_in_at,device) VALUES(?,?,?)",
                    (u["id"], datetime.now(timezone.utc).isoformat(),
                     request.user_agent.string[:180])
                )
                return redirect(url_for("feed"))

        flash("Incorrect username, email, phone number or password.")
    return render_template("auth.html", mode="login")

@app.route("/account-center", methods=["GET", "POST"])
@login_required
def account_center():
    uid = session["user_id"]
    with db() as con:
        person = con.execute(
            "SELECT username,email,phone FROM users WHERE id=?", (uid,)
        ).fetchone()
        if not person:
            abort(404)

        if request.method == "POST":
            action = request.form.get("action", "")

            if action == "contact":
                # The owner account does not need email or phone login.
                if person["username"] == OWNER_USERNAME:
                    flash("Your owner account uses username login only.")
                    return redirect(url_for("account_center"))

                email = request.form.get("email", "").strip().lower()
                phone = request.form.get("phone", "").strip()

                if email and not re.fullmatch(
                    r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\\.[a-z]{2,}",
                    email
                ):
                    flash("Please enter a valid email address.")
                    return redirect(url_for("account_center"))

                if phone and not re.fullmatch(r"\\+?[0-9]{7,15}", phone):
                    flash("Enter a phone number with 7–15 digits, optionally starting with +.")
                    return redirect(url_for("account_center"))

                try:
                    con.execute(
                        "UPDATE users SET email=?,phone=? WHERE id=?",
                        (email, phone, uid)
                    )
                    flash("Account contact details updated.")
                except sqlite3.IntegrityError:
                    flash("That email or phone number is already used by another account.")
                return redirect(url_for("account_center"))

            if action == "password":
                current = request.form.get("current_password", "")
                new_password = request.form.get("new_password", "")
                confirm = request.form.get("confirm_password", "")
                row = con.execute(
                    "SELECT password_hash FROM users WHERE id=?", (uid,)
                ).fetchone()

                if not row or not check_password_hash(row["password_hash"], current):
                    flash("Your current password is incorrect.")
                elif len(new_password) < 10:
                    flash("Your new password must have at least 10 characters.")
                elif new_password != confirm:
                    flash("The new passwords do not match.")
                else:
                    con.execute(
                        "UPDATE users SET password_hash=? WHERE id=?",
                        (generate_password_hash(new_password), uid)
                    )
                    flash("Your password has been changed.")
                return redirect(url_for("account_center"))

        history = con.execute("""
            SELECT signed_in_at,device FROM login_history
            WHERE user_id=? ORDER BY id DESC LIMIT 20
        """, (uid,)).fetchall()

    return render_template(
        "account.html", person=person, history=history,
        is_owner=(person["username"] == OWNER_USERNAME)
    )


@app.route("/logout-options")
@login_required
def logout_options():
    return render_template("logout_options.html")


@app.route("/switch-accounts")
def switch_accounts():
    return render_template("switch_accounts.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

@app.route("/feed")
@login_required
def feed():
    uid = session["user_id"]
    with db() as con:
        refresh_verification(con)
        posts = con.execute("""
            SELECT p.*, u.username, u.verified, u.profile_photo,
              (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes,
              EXISTS(SELECT 1 FROM likes l WHERE l.post_id=p.id AND l.user_id=?) AS liked
            FROM posts p JOIN users u ON u.id=p.user_id
            ORDER BY p.id DESC
        """, (uid,)).fetchall()
        stories = con.execute("""
            SELECT s.*,u.username,u.verified,u.profile_photo FROM stories s JOIN users u ON u.id=s.user_id
            WHERE s.created_at >= ? ORDER BY s.id DESC
        """, ((datetime.now(timezone.utc)-timedelta(hours=24)).isoformat(),)).fetchall()
    return render_template("feed.html", posts=posts, stories=stories, me=user_row(uid))

@app.route("/videos")
@login_required
def videos():
    uid = session["user_id"]
    with db() as con:
        posts = con.execute("""
            SELECT p.*,u.username,u.verified,u.profile_photo,
              (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes,
              EXISTS(SELECT 1 FROM likes l WHERE l.post_id=p.id AND l.user_id=?) AS liked
            FROM posts p JOIN users u ON u.id=p.user_id
            WHERE (
                lower(p.media) LIKE '%.mp4'
                OR lower(p.media) LIKE '%.webm'
                OR lower(p.media) LIKE '%.mov'
            )
            ORDER BY p.id DESC
        """, (uid,)).fetchall()
        stories = []
    return render_template("videos.html", posts=posts, me=user_row(uid))


@app.route("/post", methods=["GET", "POST"])
@login_required
def create_post():
    if request.method == "GET":
        return redirect(url_for("feed") + "#post-create")
    body = request.form.get("body", "").strip()[:2000]
    try:
        media = save_upload(request.files.get("media"))
    except ValueError as e:
        flash(str(e)); return redirect(url_for("feed"))
    if not body and not media:
        flash("Write something or attach a photo/video.")
        return redirect(url_for("feed"))
    with db() as con:
        con.execute("INSERT INTO posts(user_id,body,media,created_at) VALUES(?,?,?,?)",
                    (session["user_id"], body, media, datetime.now(timezone.utc).isoformat()))
    return redirect(url_for("feed"))

@app.route("/like/<int:post_id>", methods=["POST"])
@login_required
def like(post_id):
    with db() as con:
        exists = con.execute("SELECT 1 FROM likes WHERE user_id=? AND post_id=?", (session["user_id"],post_id)).fetchone()
        if exists:
            con.execute("DELETE FROM likes WHERE user_id=? AND post_id=?", (session["user_id"],post_id))
        else:
            con.execute("INSERT OR IGNORE INTO likes VALUES(?,?)", (session["user_id"],post_id))
            owner = con.execute("SELECT user_id FROM posts WHERE id=?", (post_id,)).fetchone()
            if owner:
                add_notification(con, owner["user_id"], session["user_id"], "like", "liked your post")
    return redirect(request.referrer or url_for("feed"))

@app.route("/comment/<int:post_id>", methods=["POST"])
@login_required
def comment(post_id):
    body = request.form.get("body","").strip()[:500]
    if body:
        with db() as con:
            con.execute("INSERT INTO comments(user_id,post_id,body,created_at) VALUES(?,?,?,?)",
                        (session["user_id"],post_id,body,datetime.now(timezone.utc).isoformat()))
            owner = con.execute("SELECT user_id FROM posts WHERE id=?", (post_id,)).fetchone()
            if owner:
                add_notification(con, owner["user_id"], session["user_id"], "comment", "commented on your post")
    return redirect(request.referrer or url_for("feed"))

@app.route("/comments/<int:post_id>")
@login_required
def comments(post_id):
    with db() as con:
        rows = con.execute("""
            SELECT c.*,u.username,u.verified FROM comments c JOIN users u ON u.id=c.user_id
            WHERE c.post_id=? ORDER BY c.id ASC
        """,(post_id,)).fetchall()
    return render_template("comments.html", comments=rows, post_id=post_id)

@app.route("/follow/<int:user_id>", methods=["POST"])
@login_required
def follow(user_id):
    me = session["user_id"]
    if me == user_id: abort(400)
    with db() as con:
        cur = con.execute("INSERT OR IGNORE INTO follows VALUES(?,?,?)",
                          (me,user_id,datetime.now(timezone.utc).isoformat()))
        if cur.rowcount:
            add_notification(con, user_id, me, "follow", "started following you")
        refresh_verification(con)
    return redirect(request.referrer or url_for("feed"))

@app.route("/unfollow/<int:user_id>", methods=["POST"])
@login_required
def unfollow(user_id):
    with db() as con:
        con.execute("DELETE FROM follows WHERE follower_id=? AND followed_id=?", (session["user_id"],user_id))
    return redirect(request.referrer or url_for("feed"))

@app.route("/explore")
@login_required
def explore():
    query = request.args.get("q", "").strip()[:40]
    pattern = "%" + query.lower() + "%"
    with db() as con:
        people = con.execute("""
            SELECT u.id,u.username,u.profile_photo,u.bio,u.verified,
            (SELECT COUNT(*) FROM follows f WHERE f.followed_id=u.id) followers,
            EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=? AND f.followed_id=u.id) following
            FROM users u
            WHERE u.id != ? AND (? = '' OR lower(u.username) LIKE ? OR lower(COALESCE(u.bio,'')) LIKE ?)
            ORDER BY CASE WHEN ? != '' AND lower(u.username)=? THEN 0 ELSE 1 END,
                     followers DESC, u.id DESC
            LIMIT 100
        """, (session["user_id"], session["user_id"], query, pattern, pattern, query, query)).fetchall()
    return render_template("explore.html", people=people, query=query)


@app.route("/edit-profile", methods=["GET", "POST"])
@login_required
def edit_profile():
    uid = session["user_id"]
    with db() as con:
        cols = [r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()]
        if "banner_photo" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN banner_photo TEXT DEFAULT ''")

        person = con.execute(
            "SELECT username,bio,profile_photo,banner_photo FROM users WHERE id=?",
            (uid,)
        ).fetchone()
        if not person:
            abort(404)

        if person["username"] == "smartowner":
            if request.method == "POST":
                bio = request.form.get("bio", "").strip()[:300]
                banner = request.files.get("banner")
                filename = ""

                if banner and banner.filename:
                    ext = banner.filename.rsplit(".", 1)[-1].lower()
                    if ext not in {"jpg", "jpeg", "png", "webp"}:
                        flash("Use a JPG, PNG or WEBP banner.")
                        return redirect(url_for("edit_profile"))
                    try:
                        banner.stream.seek(0)
                        Image.open(banner.stream).verify()
                        banner.stream.seek(0)
                        filename = save_upload(banner)
                    except Exception:
                        flash("Could not read that banner image.")
                        return redirect(url_for("edit_profile"))

                if filename:
                    con.execute(
                        "UPDATE users SET bio=?,banner_photo=? WHERE id=?",
                        (bio, filename, uid)
                    )
                else:
                    con.execute("UPDATE users SET bio=? WHERE id=?", (bio, uid))

                flash("SMART profile updated!")
                return redirect(url_for("profile", username=person["username"]))

            return render_template("owner_edit_profile.html", person=person)

        if request.method == "POST":
            bio = request.form.get("bio", "").strip()[:300]
            photo = request.files.get("photo")
            filename = ""

            if photo and photo.filename:
                ext = photo.filename.rsplit(".", 1)[-1].lower()
                if ext not in {"jpg", "jpeg", "png", "webp"}:
                    flash("Use a JPG, PNG or WEBP photo.")
                    return redirect(url_for("edit_profile"))
                try:
                    photo.stream.seek(0)
                    Image.open(photo.stream).verify()
                    photo.stream.seek(0)
                    filename = save_upload(photo)
                except Exception:
                    flash("Could not read that profile photo.")
                    return redirect(url_for("edit_profile"))

            if filename:
                con.execute("UPDATE users SET bio=?,profile_photo=? WHERE id=?",
                            (bio, filename, uid))
            else:
                con.execute("UPDATE users SET bio=? WHERE id=?", (bio, uid))

            flash("Your profile has been updated!")
            return redirect(url_for("profile", username=person["username"]))

    return render_template("edit_profile.html", person=person)

@app.route("/profile/<username>")
@login_required
def profile(username):
    with db() as con:
        cols = [r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()]
        if "banner_photo" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN banner_photo TEXT DEFAULT ''")

        u = con.execute(
            "SELECT id,username,bio,verified,profile_photo,banner_photo FROM users WHERE username=?",
            (username,)
        ).fetchone()
        if not u:
            abort(404)

        posts = con.execute(
            "SELECT * FROM posts WHERE user_id=? ORDER BY id DESC", (u["id"],)
        ).fetchall()
        likes_count = con.execute(
            "SELECT COUNT(*) n FROM likes l JOIN posts p ON p.id=l.post_id WHERE p.user_id=?",
            (u["id"],)
        ).fetchone()["n"]
        followers = con.execute(
            "SELECT COUNT(*) n FROM follows WHERE followed_id=?", (u["id"],)
        ).fetchone()["n"]
        following = con.execute(
            "SELECT COUNT(*) n FROM follows WHERE follower_id=?", (u["id"],)
        ).fetchone()["n"]
        is_following = con.execute(
            "SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?",
            (session["user_id"], u["id"])
        ).fetchone()

    template = "owner_profile.html" if u["username"] == "smartowner" else "profile.html"
    return render_template(
        template, person=u, posts=posts, likes_count=likes_count,
        followers=followers, following=following,
        is_following=bool(is_following), me=session["user_id"]
    )

@app.route("/story", methods=["GET", "POST"])
@login_required
def story():
    if request.method == "GET":
        return redirect(url_for("feed") + "#story-create")
    try:
        media = save_upload(request.files.get("media"))
    except ValueError as e:
        flash(str(e)); return redirect(url_for("feed"))
    if not media:
        flash("Choose a photo or video for your story.")
        return redirect(url_for("feed"))
    with db() as con:
        con.execute("""
            INSERT INTO stories(user_id,media,created_at,music_id,music_title,music_artist)
            VALUES(?,?,?,?,?,?)
        """, (
            session["user_id"],
            media,
            datetime.now(timezone.utc).isoformat(),
            request.form.get("music_id", ""),
            request.form.get("music_title", ""),
            request.form.get("music_artist", "")
        ))
    return redirect(url_for("feed"))


@app.route("/story/view/<int:story_id>")
@login_required
def view_story(story_id):
    uid = session["user_id"]
    cutoff = (datetime.now(timezone.utc)-timedelta(hours=24)).isoformat()

    with db() as con:
        story = con.execute("""
            SELECT s.*, u.username, u.verified, u.profile_photo
            FROM stories s
            JOIN users u ON u.id=s.user_id
            WHERE s.id=? AND s.created_at>=?
        """, (story_id, cutoff)).fetchone()

        if not story:
            abort(404)

        stories = con.execute("""
            SELECT id FROM stories
            WHERE created_at>=?
            ORDER BY id ASC
        """, (cutoff,)).fetchall()

    ids = [r["id"] for r in stories]
    index = ids.index(story_id)

    previous_id = ids[index-1] if index > 0 else None
    next_id = ids[index+1] if index < len(ids)-1 else None

    return render_template(
        "story_view.html",
        story=story,
        previous_id=previous_id,
        next_id=next_id
    )

@app.route("/report/<int:post_id>", methods=["POST"])
@login_required
def report(post_id):
    reason = request.form.get("reason","").strip()[:300] or "Other"
    with db() as con:
        con.execute("INSERT INTO reports(reporter_id,post_id,reason,created_at) VALUES(?,?,?,?)",
                    (session["user_id"],post_id,reason,datetime.now(timezone.utc).isoformat()))
    flash("Report sent to the SMART admin team.")
    return redirect(request.referrer or url_for("feed"))

@app.route("/admin")
@admin_required
def admin():
    with db() as con:
        users = con.execute("""
            SELECT u.id,u.username,u.profile_photo,u.verified,
            (SELECT COUNT(*) FROM follows f WHERE f.followed_id=u.id) followers
            FROM users u ORDER BY u.id DESC
        """).fetchall()
        reports = con.execute("""
            SELECT r.*,u.username reporter FROM reports r JOIN users u ON u.id=r.reporter_id
            WHERE r.status='open' ORDER BY r.id DESC
        """).fetchall()
    return render_template("admin.html", users=users, reports=reports)


@app.route("/admin/official-password", methods=["POST"])
@admin_required
def admin_official_password():
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")

    if len(password) < 10:
        flash("Use a password with at least 10 characters.")
        return redirect(url_for("admin"))

    if password != confirm:
        flash("The passwords do not match.")
        return redirect(url_for("admin"))

    with db() as con:
        official = con.execute(
            "SELECT id FROM users WHERE username='smart_official'"
        ).fetchone()

        if not official:
            flash("The official account was not found.")
            return redirect(url_for("admin"))

        con.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (generate_password_hash(password), official["id"])
        )

    flash("The @smart_official password has been updated.")
    return redirect(url_for("admin"))


@app.route("/admin/verify/<int:user_id>", methods=["POST"])
@admin_required
def admin_verify(user_id):
    with db() as con:
        con.execute("UPDATE users SET verified=1-verified WHERE id=?", (user_id,))
    return redirect(url_for("admin"))

@app.route("/admin/report/<int:report_id>/close", methods=["POST"])
@admin_required
def close_report(report_id):
    with db() as con:
        con.execute("UPDATE reports SET status='closed' WHERE id=?", (report_id,))
    return redirect(url_for("admin"))


@app.route("/inbox")
@login_required
def inbox():
    uid = session["user_id"]
    with db() as con:
        people = con.execute("""
            SELECT u.id,u.username,u.verified,u.profile_photo,
              (SELECT body FROM messages m
               WHERE (m.sender_id=u.id AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=u.id)
               ORDER BY m.id DESC LIMIT 1) last_message,
              (SELECT MAX(id) FROM messages m
               WHERE (m.sender_id=u.id AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=u.id)) last_id
            FROM users u
            WHERE u.id IN (
              SELECT sender_id FROM messages WHERE recipient_id=?
              UNION SELECT recipient_id FROM messages WHERE sender_id=?
            )
            ORDER BY last_id DESC
        """, (uid,uid,uid,uid,uid,uid)).fetchall()
    return render_template("inbox.html", people=people)


def save_chat_photo(file):
    if not file or not file.filename:
        return ""
    allowed = {"png", "jpg", "jpeg", "gif", "webp"}
    if "." not in file.filename:
        raise ValueError("Choose an image.")
    ext = file.filename.rsplit(".", 1)[1].lower()
    if ext not in allowed or not (file.mimetype or "").startswith("image/"):
        raise ValueError("Only image files are allowed.")
    return save_upload(file)

def save_chat_media(file):
    if not file or not file.filename:
        return ""
    if "." not in file.filename:
        raise ValueError("Choose a photo or video.")
    ext = file.filename.rsplit(".", 1)[1].lower()
    mime = (file.mimetype or "").lower()
    if ext in {"png", "jpg", "jpeg", "gif", "webp"} and mime.startswith("image/"):
        return save_upload(file)
    if ext in {"mp4", "webm"} and mime.startswith("video/"):
        return save_upload(file)
    raise ValueError("Choose a JPG, PNG, WEBP, MP4 or WEBM file.")


@app.route("/messages/<int:other_id>", methods=["GET", "POST"])
@login_required
def conversation(other_id):
    uid = session["user_id"]
    if uid == other_id:
        abort(400)

    with db() as con:
        other = con.execute(
            "SELECT id,username,verified,profile_photo FROM users WHERE id=?",
            (other_id,)
        ).fetchone()
        if not other:
            abort(404)

        if request.method == "POST":
            body = request.form.get("body", "").strip()[:2000]
            try:
                media = save_chat_media(request.files.get("photo"))
            except ValueError:
                abort(400)

            if body or media:
                con.execute("""
                    INSERT INTO messages
                    (sender_id,recipient_id,body,created_at,media)
                    VALUES(?,?,?,?,?)
                """, (
                    uid, other_id, body,
                    datetime.now(timezone.utc).isoformat(), media
                ))
                add_notification(con, other_id, uid, "message", "sent you a message")

            return redirect(url_for("conversation", other_id=other_id))

        rows = con.execute("""
            SELECT m.*,u.username sender_name,u.verified sender_verified,u.profile_photo sender_photo
            FROM messages m
            JOIN users u ON u.id=m.sender_id
            WHERE (m.sender_id=? AND m.recipient_id=?)
               OR (m.sender_id=? AND m.recipient_id=?)
            ORDER BY m.id ASC LIMIT 300
        """, (uid, other_id, other_id, uid)).fetchall()

    return render_template(
        "conversation.html", person=other, messages=rows, me=uid
    )


@app.route("/groups")
@login_required
def groups():
    uid = session["user_id"]
    with db() as con:
        rows = con.execute("""
            SELECT g.id,g.name,g.owner_id,
              (SELECT body FROM group_messages m
               WHERE m.group_id=g.id ORDER BY m.id DESC LIMIT 1) last_message
            FROM chat_groups g
            JOIN group_members gm ON gm.group_id=g.id
            WHERE gm.user_id=?
            ORDER BY g.id DESC
        """, (uid,)).fetchall()
    return render_template("groups.html", groups=rows)


@app.route("/groups/create", methods=["POST"])
@login_required
def create_group():
    uid = session["user_id"]
    name = request.form.get("name", "").strip()[:60]
    if len(name) < 2:
        abort(400)

    with db() as con:
        cur = con.execute("""
            INSERT INTO chat_groups(name,owner_id,created_at)
            VALUES(?,?,?)
        """, (name, uid, datetime.now(timezone.utc).isoformat()))
        gid = cur.lastrowid
        con.execute("""
            INSERT INTO group_members(group_id,user_id,joined_at)
            VALUES(?,?,?)
        """, (gid, uid, datetime.now(timezone.utc).isoformat()))

    return redirect(url_for("group_chat", group_id=gid))


@app.route("/groups/<int:group_id>", methods=["GET", "POST"])
@login_required
def group_chat(group_id):
    uid = session["user_id"]

    with db() as con:
        group = con.execute(
            "SELECT * FROM chat_groups WHERE id=?", (group_id,)
        ).fetchone()
        if not group:
            abort(404)

        member = con.execute("""
            SELECT 1 FROM group_members
            WHERE group_id=? AND user_id=?
        """, (group_id, uid)).fetchone()
        if not member:
            abort(403)

        if request.method == "POST":
            body = request.form.get("body", "").strip()[:2000]
            try:
                media = save_chat_photo(request.files.get("photo"))
            except ValueError:
                abort(400)

            if body or media:
                con.execute("""
                    INSERT INTO group_messages
                    (group_id,sender_id,body,created_at,media)
                    VALUES(?,?,?,?,?)
                """, (
                    group_id, uid, body,
                    datetime.now(timezone.utc).isoformat(), media
                ))
            return redirect(url_for("group_chat", group_id=group_id))

        messages = con.execute("""
            SELECT m.*,u.username sender_name,u.verified sender_verified
            FROM group_messages m
            JOIN users u ON u.id=m.sender_id
            WHERE m.group_id=?
            ORDER BY m.id ASC LIMIT 300
        """, (group_id,)).fetchall()

        members = con.execute("""
            SELECT u.username,u.verified FROM group_members gm
            JOIN users u ON u.id=gm.user_id
            WHERE gm.group_id=? ORDER BY u.username
        """, (group_id,)).fetchall()

    return render_template(
        "group_chat.html", group=group, messages=messages,
        members=members, me=uid, is_owner=(group["owner_id"] == uid)
    )


@app.route("/groups/<int:group_id>/invite", methods=["POST"])
@login_required
def invite_group_member(group_id):
    uid = session["user_id"]
    username = request.form.get("username", "").strip()

    with db() as con:
        group = con.execute(
            "SELECT * FROM chat_groups WHERE id=?", (group_id,)
        ).fetchone()
        if not group:
            abort(404)
        if group["owner_id"] != uid:
            abort(403)

        person = con.execute(
            "SELECT id FROM users WHERE lower(username)=lower(?)",
            (username,)
        ).fetchone()
        if not person:
            flash("That username was not found.")
        else:
            con.execute("""
                INSERT OR IGNORE INTO group_members
                (group_id,user_id,joined_at) VALUES(?,?,?)
            """, (group_id, person["id"], datetime.now(timezone.utc).isoformat()))
            flash("Member invited successfully.")

    return redirect(url_for("group_chat", group_id=group_id))


@app.route("/notifications")
@login_required
def notifications():
    uid = session["user_id"]
    with db() as con:
        rows = con.execute("""
            SELECT n.*,u.username actor_name,u.verified actor_verified FROM notifications n
            LEFT JOIN users u ON u.id=n.actor_id
            WHERE n.user_id=? ORDER BY n.id DESC LIMIT 100
        """, (uid,)).fetchall()
        con.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (uid,))
    return render_template("notifications.html", notifications=rows)

@app.route("/premium", methods=["GET", "POST"])
@login_required
def premium():
    if request.method == "POST":
        interest = request.form.get("interest", "premium features").strip()[:120]
        with db() as con:
            con.execute(
                "INSERT INTO premium_requests(user_id,interest,created_at) VALUES(?,?,?)",
                (session["user_id"], interest or "premium features", datetime.now(timezone.utc).isoformat())
            )
        flash("Your Premium interest has been saved. No payment was taken.")
        return redirect(url_for("premium"))
    return render_template("premium.html")

@app.route("/manifest.json")
def manifest():
    return app.send_static_file("manifest.json")

@app.errorhandler(413)
def too_large(_):
    flash("File is too large. Maximum upload size is 20 MB.")
    return redirect(url_for("feed"))

init_db()


# SMART safe upgrade: additive theme migration and settings
_smart_theme_ready = False

@app.before_request
def smart_v2_safe_migrations():
    global _smart_theme_ready
    if _smart_theme_ready:
        return
    with db() as con:
        additions = {
            "users": {"theme": "TEXT DEFAULT 'black'", "email": "TEXT DEFAULT ''", "phone": "TEXT DEFAULT ''"},
            "stories": {"music_id": "TEXT DEFAULT ''", "music_title": "TEXT DEFAULT ''", "music_artist": "TEXT DEFAULT ''"},
            "messages": {"media": "TEXT DEFAULT ''"},
        }
        for table, wanted in additions.items():
            existing = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for column, definition in wanted.items():
                if column not in existing:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS login_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            signed_in_at TEXT NOT NULL, device TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS chat_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS group_members (
            group_id INTEGER NOT NULL REFERENCES chat_groups(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            joined_at TEXT NOT NULL, PRIMARY KEY(group_id,user_id)
        );
        CREATE TABLE IF NOT EXISTS group_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL REFERENCES chat_groups(id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            media TEXT DEFAULT ''
        );
        """)
        group_cols = {r[1] for r in con.execute("PRAGMA table_info(group_messages)")}
        if "media" not in group_cols:
            con.execute("ALTER TABLE group_messages ADD COLUMN media TEXT DEFAULT ''")
    _smart_theme_ready = True

@app.context_processor
def smart_theme_context():
    theme = "black"
    uid = session.get("user_id")
    if uid:
        try:
            with db() as con:
                row = con.execute("SELECT theme FROM users WHERE id=?", (uid,)).fetchone()
                if row and row["theme"] in ("black", "white", "blue"):
                    theme = row["theme"]
        except Exception:
            pass
    return {"smart_theme": theme}

@app.route("/settings/appearance", methods=["GET", "POST"])
@login_required
def smart_appearance_settings():
    uid = session["user_id"]
    if request.method == "POST":
        theme = request.form.get("theme", "black")
        if theme not in ("black", "white", "blue"):
            flash("Please choose a valid theme.")
            return redirect(url_for("smart_appearance_settings"))
        with db() as con:
            con.execute("UPDATE users SET theme=? WHERE id=?", (theme, uid))
        flash("Appearance saved.")
        return redirect(url_for("smart_appearance_settings"))
    with db() as con:
        row = con.execute("SELECT theme FROM users WHERE id=?", (uid,)).fetchone()
    return render_template("smart_appearance.html",
                           selected_theme=(row["theme"] or "black") if row else "black")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), debug=False)
