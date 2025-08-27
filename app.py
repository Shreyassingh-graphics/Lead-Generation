from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import check_password_hash, generate_password_hash
import mysql.connector
import math
import praw
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

app = Flask(__name__)
app.secret_key = 'supersecretkey'

# ---------------------------
# MySQL DB config
# ---------------------------
db_config = {
    'host': 'localhost',
    'user': 'root',
    'password': '',
    'database': 'LeadFinder'
}
# ---------------------------
# Database Connection Helper
# ---------------------------
def get_db_connection():
    return mysql.connector.connect(
        host=db_config['host'],
        user=db_config['user'],
        password=db_config['password'],
        database=db_config['database']
    )


# NOTE: Make sure your DB has these columns:
# users(id, name, email, password_hash, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)
# queries(id, user_id, query_text, status, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)
# query_results(id, query_id, post_id, similarity_score, rank_position)

# ---------------------------
# Dummy admin (move to DB later if you like)
# ---------------------------
dummy_admin = {
    'email': 'b220032@nitsikkim.ac.in',
    'password': '123@dmin',
    'name': 'Admin'
}

# ---------------------------
# Reddit API (PRAW)
# ---------------------------
reddit = praw.Reddit(
    client_id='Zzg0oTq0ndvMQb2MxsmnKg',
    client_secret='HgmJxgxItmN85F8gmvkpnmmKtNdTLg',
    user_agent='RedditScraperBot/0.1 by u/Puzzleheaded-Tip8347'
)

# ---------------------------
# Helpers
# ---------------------------
def fetch_posts_for_query(query_text: str, limit: int = 120):
    """Fetch recent Reddit posts that match the query across all subreddits."""
    posts = []
    try:
        results = reddit.subreddit("all").search(query_text, sort="new", limit=limit)
        for p in results:
            posts.append({
                "id": p.id,
                "title": p.title or "",
                "selftext": p.selftext or "",
                "score": int(p.score or 0),
                "url": f"https://www.reddit.com{p.permalink}",
            })
    except Exception as e:
        print("PRAW error:", e)
    return posts


def rank_posts_by_similarity(query_text: str, posts: list, top_k: int = 5):
    """TF-IDF over titles+texts, cosine similarity to the multi-word query, boosted by log(1+score)."""
    if not posts:
        return []

    docs = [(p["title"] + " " + p["selftext"]).strip() for p in posts]
    vectorizer = TfidfVectorizer(stop_words='english', max_features=20000)
    tfidf = vectorizer.fit_transform([query_text] + docs)
    sims = cosine_similarity(tfidf[0:1], tfidf[1:]).flatten()

    ranked = []
    for i, p in enumerate(posts):
        boosted = float(sims[i]) * (1.0 + math.log1p(max(p["score"], 0)))
        ranked.append({**p, "similarity": boosted})

    ranked.sort(key=lambda x: x["similarity"], reverse=True)
    for idx, p in enumerate(ranked[:top_k], start=1):
        p["rank_position"] = idx
    return ranked[:top_k]


def process_query(query_text, top_k: int = 5):
    """Fetch + rank in one call."""
    posts = fetch_posts_for_query(query_text, limit=120)
    ranked = rank_posts_by_similarity(query_text, posts, top_k=top_k)
    return ranked

# ---------------------------
# Routes
# ---------------------------

@app.route('/', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']

        # Admin login
        if email == dummy_admin['email'] and password == dummy_admin['password']:
            session['admin'] = dummy_admin['name']
            return redirect(url_for('admin_dashboard'))

        # User login
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user'] = user['name']   # string
            session['user_id'] = user['id']
            return redirect(url_for('user_dashboard'))

        flash('Invalid credentials', 'danger')

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name'].strip()
        email = request.form['email'].strip().lower()
        password = request.form['password']

        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cursor.fetchone():
            flash('Email already registered', 'danger')
            cursor.close()
            conn.close()
            return redirect(url_for('register'))

        hashed_password = generate_password_hash(password)
        cursor.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s)",
            (name, email, hashed_password)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash('Registration successful! Please log in.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/user_dashboard', methods=['GET'])
def user_dashboard():
    if 'user' not in session:
        return redirect(url_for('login'))

    # Get user's queries for display in dashboard
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT id, query_text, status, created_at FROM queries WHERE user_id = %s ORDER BY created_at DESC LIMIT 10",
        (session['user_id'],)
    )
    user_queries = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('user_dashboard.html', user=session['user'], user_queries=user_queries)


@app.route('/submit_query', methods=['POST'])
def submit_query():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    query_text = request.form.get('query_text', '').strip()
    if not query_text:
        flash('Query text cannot be empty.', 'warning')
        return redirect(url_for('user_dashboard'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor()

    # Save query with 'not approved' status
    cursor.execute(
        "INSERT INTO queries (user_id, query_text, status) VALUES (%s, %s, %s)",
        (session['user_id'], query_text, 'not approved')
    )
    conn.commit()

    cursor.close()
    conn.close()

    flash("Query submitted successfully. Waiting for admin approval.", "success")
    return redirect(url_for('user_dashboard'))


@app.route('/admin_dashboard', methods=['GET'])
def admin_dashboard():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    
    # Get total users count
    cursor.execute("SELECT COUNT(*) as count FROM users")
    total_users = cursor.fetchone()['count']
    
    # Get total queries count
    cursor.execute("SELECT COUNT(*) as count FROM queries")
    total_queries = cursor.fetchone()['count']
    
    # Get total responses count (reddit posts)
    cursor.execute("SELECT COUNT(*) as count FROM reddit_posts")
    total_responses = cursor.fetchone()['count']
    
    # Get pending queries count (both 'pending' and 'not approved' status)
    cursor.execute("SELECT COUNT(*) as count FROM queries WHERE status = 'pending' OR status = 'not approved'")
    pending_queries = cursor.fetchone()['count']
    
    cursor.close()
    conn.close()

    return render_template('admin_dashboard.html', 
                         admin=session['admin'],
                         total_users=total_users,
                         total_queries=total_queries,
                         total_responses=total_responses,
                         pending_queries=pending_queries)


@app.route('/admin/admin_pending_queries')
def admin_pending_queries():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor()
    cursor.execute("""
        SELECT q.id, u.name, q.query_text, q.status
        FROM queries q
        LEFT JOIN users u ON q.user_id = u.id
        WHERE q.status = 'not approved'
        ORDER BY q.created_at DESC
    """)
    queries = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('admin_pending_queries.html', queries=queries, admin=session['admin'])


@app.route('/admin/monitor_responses', methods=['GET'])
def monitor_responses():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM reddit_posts ORDER BY created_utc DESC")
    posts = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('admin_monitor_responses.html', posts=posts, admin=session['admin'])


@app.route('/admin/view_users')
def admin_view_users():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, name, email, created_at FROM users ORDER BY created_at DESC")
    users = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('admin_view_users.html', users=users, admin=session['admin'])



@app.route("/admin/approve_query/<int:query_id>")
def approve_query(query_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    # Mark query as approved
    cursor.execute("UPDATE queries SET status = 'approved' WHERE id = %s", (query_id,))
    conn.commit()

    # Fetch the actual query text
    cursor.execute("SELECT query_text FROM queries WHERE id = %s", (query_id,))
    query_row = cursor.fetchone()
    if not query_row:
        flash("Query not found", "danger")
        cursor.close()
        conn.close()
        return redirect(url_for("admin_dashboard"))
    query_text = query_row["query_text"]

    # -------------------------
    # Step 1: Fetch Reddit posts
    # -------------------------
    posts = fetch_posts_for_query(query_text, limit=120)

    # -------------------------
    # Step 2: Rank them
    # -------------------------
    ranked_posts = rank_posts_by_similarity(query_text, posts, top_k=5)

        # -------------------------
    # Step 3: Save posts into reddit_posts first, then query_results
    # -------------------------
    cursor2 = conn.cursor()

    # First, insert the Reddit posts into reddit_posts table
    for p in ranked_posts:
        cursor2.execute("""
            INSERT IGNORE INTO reddit_posts 
            (id, title, selftext, url, score) 
            VALUES (%s, %s, %s, %s, %s)
        """, (p["id"], p["title"], p["selftext"], p["url"], p["score"]))

    # Then insert into query_results
    cursor2.execute("DELETE FROM query_results WHERE query_id = %s", (query_id,))
    for p in ranked_posts:
        cursor2.execute(
            """
            INSERT INTO query_results (query_id, post_id, similarity_score, rank_position)
            VALUES (%s, %s, %s, %s)
            """,
            (query_id, p["id"], float(p["similarity"]), int(p["rank_position"]))
        )
    conn.commit()


    cursor2.close()
    cursor.close()
    conn.close()

    flash("Query approved and results generated!", "success")
    return redirect(url_for("admin_dashboard"))



@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


@app.route('/my_queries')
def my_queries():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT id, query_text, status, created_at FROM queries WHERE user_id = %s ORDER BY created_at DESC",
        (session['user_id'],)
    )
    queries = cursor.fetchall()
    cursor.close()
    conn.close()

    # In your template, reference {{ user }} (string), not {{ user.name }}
    return render_template('my_queries.html', queries=queries, user=session['user'])


@app.route('/user/view_queries', methods=['GET'])
def user_view_queries():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT id, query_text, status, created_at FROM queries WHERE user_id = %s ORDER BY created_at DESC",
        (session['user_id'],)
    )
    queries = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('my_queries.html', queries=queries, user=session['user'])

@app.route('/view_results/<int:query_id>')
def view_results(query_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)

    # Verify this query belongs to the user and is approved
    cursor.execute("""
        SELECT q.id, q.query_text, q.status 
        FROM queries q 
        WHERE q.id = %s AND q.user_id = %s
    """, (query_id, session['user_id']))
    
    query = cursor.fetchone()
    if not query:
        flash('Query not found or access denied', 'danger')
        cursor.close()
        conn.close()
        return redirect(url_for('user_dashboard'))

    if query['status'] != 'approved':
        flash('Query is not yet approved', 'warning')
        cursor.close()
        conn.close()
        return redirect(url_for('user_dashboard'))

    # Get the top 5 results
    cursor.execute("""
        SELECT qr.rank_position, qr.similarity_score,
               rp.title, rp.selftext, rp.url, rp.score
        FROM query_results qr
        JOIN reddit_posts rp ON qr.post_id = rp.id
        WHERE qr.query_id = %s
        ORDER BY qr.rank_position ASC
        LIMIT 5
    """, (query_id,))
    
    results = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template('view_results.html', query=query, results=results)

if __name__ == '__main__':
    app.run(debug=True)
