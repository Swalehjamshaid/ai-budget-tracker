import os
import re
from datetime import datetime, date, timedelta
import sqlite3
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
from email.message import EmailMessage
import smtplib
from PIL import Image
import bcrypt
import secrets
import string

# Best-effort imports for optional features
try:
    import pytesseract
    TESS_AVAILABLE = True
except ImportError:
    TESS_AVAILABLE = False

try:
    import speech_recognition as sr
    SR_AVAILABLE = True
except ImportError:
    SR_AVAILABLE = False

# Secrets for sensitive information (e.g., email credentials)
EMAIL_USERNAME = st.secrets.get("EMAIL_USERNAME")
EMAIL_APP_PASSWORD = st.secrets.get("EMAIL_APP_PASSWORD")
OPENAI_KEY = st.secrets.get("OPENAI_API_KEY")

# ----------------------------
# SQLite setup & DB functions
# ----------------------------
@st.cache_resource(show_spinner=False)
def get_conn():
    conn = sqlite3.connect("finance.db", check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            email TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            type TEXT CHECK(type IN ('Income','Expense')),
            category TEXT,
            amount REAL,
            date TEXT,
            description TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            goal_name TEXT,
            target_amount REAL,
            current_amount REAL DEFAULT 0
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            achievement TEXT,
            date TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            category TEXT,
            budget_amount REAL,
            month TEXT
        )
    """)
    c.execute('''
        CREATE TABLE IF NOT EXISTS recurring_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            type TEXT,
            category TEXT,
            amount REAL,
            start_date TEXT,
            frequency TEXT,
            description TEXT
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS investments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            asset_name TEXT,
            units REAL,
            purchase_price REAL,
            purchase_date TEXT
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            debt_name TEXT,
            total_amount REAL,
            paid_amount REAL,
            interest_rate REAL
        )
    ''')
    conn.commit()
    return conn

conn = get_conn()

def run_query(query, params=()):
    cur = conn.cursor()
    cur.execute(query, params)
    conn.commit()
    return cur

# ----------------------------
# Auth
# ----------------------------
def signup(username: str, password: str, email: str) -> bool:
    try:
        hashed_password = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        run_query("INSERT INTO users(username,password,email) VALUES (?,?,?)", (username, hashed_password, email))
        return True
    except sqlite3.IntegrityError:
        return False

def login(username: str, password: str) -> bool:
    cur = run_query("SELECT password FROM users WHERE username=?", (username,))
    stored_hash = cur.fetchone()
    if stored_hash:
        return bcrypt.checkpw(password.encode('utf-8'), stored_hash[0].encode('utf-8'))
    return False

def get_user_email(username):
    cur = run_query("SELECT email FROM users WHERE username=?", (username,))
    row = cur.fetchone()
    return row[0] if row else None

# ----------------------------
# Transactions
# ----------------------------
def add_transaction(username, t_type, category, amount, d_str, description):
    run_query(
        """
        INSERT INTO transactions(username,type,category,amount,date,description)
        VALUES(?,?,?,?,?,?)
        """,
        (username, t_type, category, float(amount), d_str, description),
    )

def delete_transaction(transaction_id):
    run_query("DELETE FROM transactions WHERE id=?", (transaction_id,))

def get_transactions(username) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM transactions WHERE username=? ORDER BY date ASC",
        conn,
        params=(username,),
    )

# ----------------------------
# Budgets
# ----------------------------
def add_budget(username, category, amount, month):
    run_query(
        "INSERT INTO budgets (username, category, budget_amount, month) VALUES (?, ?, ?, ?)",
        (username, category, amount, month)
    )

def get_budgets(username, month) -> pd.DataFrame:
    return pd.read_sql_query(
        f"SELECT * FROM budgets WHERE username='{username}' AND month='{month}'",
        conn
    )

# ----------------------------
# Recurring Transactions
# ----------------------------
def add_recurring_transaction(username, t_type, category, amount, start_date, frequency, description):
    run_query('INSERT INTO recurring_transactions (username, type, category, amount, start_date, frequency, description) VALUES (?, ?, ?, ?, ?, ?, ?)',
              (username, t_type, category, amount, start_date, frequency, description))

def get_recurring_transactions(username):
    return pd.read_sql_query(f'SELECT * FROM recurring_transactions WHERE username="{username}"', conn)

def generate_recurring_transactions():
    c = conn.cursor()
    c.execute('SELECT * FROM recurring_transactions')
    recurring_txns = c.fetchall()
    
    current_date = datetime.now().date()
    
    for txn in recurring_txns:
        txn_id, username, t_type, category, amount, start_date_str, frequency, description = txn
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        
        last_generated_date_row = c.execute('SELECT MAX(date) FROM transactions WHERE username=? AND description=?', (username, description)).fetchone()[0]
        last_generated_date = datetime.strptime(last_generated_date_row, '%Y-%m-%d').date() if last_generated_date_row else start_date - timedelta(days=1)
        
        temp_date = last_generated_date
        while temp_date < current_date:
            if frequency == 'Daily':
                temp_date += timedelta(days=1)
            elif frequency == 'Weekly':
                temp_date += timedelta(weeks=1)
            elif frequency == 'Monthly':
                temp_date = (temp_date.replace(day=1) + timedelta(days=32)).replace(day=min(temp_date.day, 28))

            if temp_date <= current_date:
                run_query('INSERT INTO transactions (username, type, category, amount, date, description) VALUES (?, ?, ?, ?, ?, ?)',
                          (username, t_type, category, amount, str(temp_date), description))

# ----------------------------
# Investments & Debts
# ----------------------------
def add_investment(username, asset_name, units, purchase_price, purchase_date):
    run_query('INSERT INTO investments (username, asset_name, units, purchase_price, purchase_date) VALUES (?, ?, ?, ?, ?)',
              (username, asset_name, units, purchase_price, purchase_date))

def get_investments(username):
    return pd.read_sql_query(f'SELECT * FROM investments WHERE username="{username}"', conn)

def add_debt(username, debt_name, total_amount, paid_amount, interest_rate):
    run_query('INSERT INTO debts (username, debt_name, total_amount, paid_amount, interest_rate) VALUES (?, ?, ?, ?, ?)',
              (username, debt_name, total_amount, paid_amount, interest_rate))

def get_debts(username):
    return pd.read_sql_query(f'SELECT * FROM debts WHERE username="{username}"', conn)

def update_debt_payment(debt_id, amount):
    run_query('UPDATE debts SET paid_amount = paid_amount + ? WHERE id=?', (amount, debt_id))

# ----------------------------
# Goals
# ----------------------------
def add_goal(username, goal_name, target_amount):
    run_query(
        "INSERT INTO goals(username,goal_name,target_amount,current_amount) VALUES(?,?,?,0)",
        (username, goal_name, float(target_amount)),
    )

def get_goals(username) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM goals WHERE username=? ORDER BY id DESC",
        conn,
        params=(username,),
    )

def update_goal_progress(username, goal_id, amount):
    run_query(
        "UPDATE goals SET current_amount=current_amount+? WHERE username=? AND id=?",
        (float(amount), username, int(goal_id)),
    )

# ----------------------------
# Gamification: Achievements
# ----------------------------
def add_achievement(username, achievement):
    run_query('INSERT INTO achievements (username, achievement, date) VALUES (?, ?, ?)',
              (username, achievement, str(datetime.now().date())))

def get_achievements(username) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM achievements WHERE username=? ORDER BY id DESC",
        conn,
        params=(username,),
    )

def check_achievements(username, t_type, category, amount):
    # Example: First transaction
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM transactions WHERE username=?', (username,))
    count = c.fetchone()[0]
    if count == 1:
        add_achievement(username, "First Transaction Recorded!")

    # Example: First big expense in a category
    if t_type == 'Expense' and amount > 500:
        add_achievement(username, "First major expense!")

# ----------------------------
# AI & Utilities
# ----------------------------
def ai_budget_suggestions(transactions_df):
    suggestions = []
    if not transactions_df.empty:
        category_totals = transactions_df.groupby('category')['amount'].sum().sort_values(ascending=False)
        suggestions.append("Here are some personalized budget suggestions:")
        for category, total in category_totals.items():
            if total > 500:
                suggestions.append(f"Consider reducing spending in '{category}'. It's a significant part of your budget.")
            else:
                suggestions.append(f"Good control on spending in '{category}'. Keep it up!")
    else:
        suggestions.append("Add more transactions to get personalized AI budget suggestions.")
    return suggestions

def get_spending_prediction(transactions_df, months=3):
    if transactions_df.empty:
        return "Not enough data to make a prediction."
    
    transactions_df['date'] = pd.to_datetime(transactions_df['date'])
    end_date = datetime.now()
    start_date = end_date - timedelta(days=months * 30)
    
    recent_txns = transactions_df[(transactions_df['date'] >= start_date) & (transactions_df['date'] <= end_date)]
    
    if recent_txns.empty:
        return "Not enough recent data to make a prediction."
    
    monthly_spending = recent_txns.groupby(recent_txns['date'].dt.to_period('M'))['amount'].sum()
    avg_monthly_spending = monthly_spending.mean()
    
    return f"Based on your last {months} months of spending, your average monthly expense is **${avg_monthly_spending:,.2f}**."

def ocr_extract_amount(image_file):
    try:
        img = Image.open(image_file)
        text = pytesseract.image_to_string(img)
        for line in text.split('\n'):
            words = line.replace(',', '').split()
            for word in words:
                if '.' in word and word.replace('.', '').isdigit():
                    return float(word)
        return 0.0
    except Exception as e:
        st.error(f"OCR processing failed: {e}")
        return 0.0

def transcribe_wav(file):
    try:
        r = sr.Recognizer()
        with sr.AudioFile(file) as source:
            audio = r.record(source)
        return r.recognize_google(audio)
    except Exception:
        return None

def parse_transaction_from_text(text: str) -> dict:
    text_l = text.lower()
    amt_match = re.search(r"(\d+[\.]?\d*)", text_l)
    amount = float(amt_match.group(1)) if amt_match else None
    known = ["groceries", "food", "dining", "rent", "transport", "fuel", "shopping", "entertainment", "subscriptions", "bills", "health", "education"]
    category = None
    for k in known:
        if k in text_l:
            category = k.capitalize() if k != "food" else "Dining"
            break
    t_type = "Expense"
    return {"amount": amount, "category": category, "type": t_type}

def send_email(to_email: str, subject: str, body: str) -> tuple[bool, str]:
    if not EMAIL_USERNAME or not EMAIL_APP_PASSWORD:
        return False, "Email credentials not set in Streamlit secrets."
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = EMAIL_USERNAME
        msg["To"] = to_email
        msg.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(EMAIL_USERNAME, EMAIL_APP_PASSWORD)
            server.send_message(msg)
        return True, "Sent"
    except Exception as e:
        return False, str(e)

# ----------------------------
# UI
# ----------------------------
st.set_page_config(page_title="AI Budget Tracker", page_icon="💰", layout="wide")
st.title("💰 AI-Powered Budget & Expense Tracker")

if 'logged_in' not in st.session_state:
    st.session_state['logged_in'] = False

if not st.session_state['logged_in']:
    menu = st.sidebar.radio("Account", ["Login", "Sign up"])
    if menu == "Sign up":
        st.subheader("Create your account")
        with st.form("signup_form"):
            su_user = st.text_input("Username")
            su_pass = st.text_input("Password", type="password")
            su_email = st.text_input("Email (for summaries)")
            if st.form_submit_button("Sign up"):
                if signup(su_user, su_pass, su_email):
                    st.success("Account created. Please log in.")
                else:
                    st.error("Username already exists. Try another.")

    else:
        st.subheader("Login")
        with st.form("login_form"):
            ln_user = st.text_input("Username")
            ln_pass = st.text_input("Password", type="password")
            if st.form_submit_button("Login"):
                if login(ln_user, ln_pass):
                    st.session_state['logged_in'] = True
                    st.session_state['username'] = ln_user
                    st.success(f"Welcome back, {ln_user}!")
                    st.rerun()
                else:
                    st.error("Invalid credentials.")
else:
    st.sidebar.write(f"Logged in as: **{st.session_state['username']}**")
    st.sidebar.button("Logout", on_click=lambda: st.session_state.clear())

    if 'recurring_generated' not in st.session_state:
        generate_recurring_transactions()
        st.session_state['recurring_generated'] = True

    tabs = st.tabs([
        "➕ Add Txn", "📄 Transactions", "📊 Analytics", "🗓️ Budgeting", "🎯 Goals", 
        "🤖 AI Coach", "🏅 Achievements", "🔁 Recurring", "🧾 Receipt OCR", 
        "🎙️ Voice", "📧 Email", "💰 Investments", "💸 Debt Tracker", "📈 Forecasting"
    ])

    with tabs[0]:
        st.header("Add a Transaction")
        with st.form("new_transaction_form"):
            t_type = st.selectbox("Type", ["Income", "Expense"])
            category = st.text_input("Category")
            amount = st.number_input("Amount", min_value=0.0, format="%.2f")
            date_input = st.date_input("Date")
            description = st.text_input("Description")
            submit_button = st.form_submit_button("Add Transaction")
            if submit_button:
                if not category or not amount or not date_input:
                    st.error("Please fill in all the required fields.")
                else:
                    add_transaction(st.session_state.username, t_type, category, amount, str(date_input), description)
                    st.success("Transaction added!")
                    check_achievements(st.session_state.username, t_type, category, amount)
                    st.rerun()

    with tabs[1]:
        st.header("Your Transactions")
        df = get_transactions(st.session_state.username)
        if not df.empty:
            st.dataframe(df, use_container_width=True)
            st.markdown("---")
            st.subheader("Delete a Transaction")
            transaction_ids = df['id'].tolist()
            txn_to_delete = st.selectbox("Select ID to delete", options=transaction_ids)
            if st.button("Delete"):
                delete_transaction(txn_to_delete)
                st.success(f"Transaction with ID {txn_to_delete} has been deleted.")
                st.rerun()
        else:
            st.info("No transactions to display.")
    
    with tabs[2]:
        st.header("Analytics & Dashboard")
        df = get_transactions(st.session_state.username)
        if not df.empty:
            df['date'] = pd.to_datetime(df['date'])
            st.markdown("#### Spending by Category")
            exp = df[df['type'] == 'Expense']
            if not exp.empty:
                fig_pie = px.pie(exp, names='category', values='amount', title='Spending by Category')
                st.plotly_chart(fig_pie)
            else:
                st.info("No expenses to chart yet.")
            
            st.markdown("---")
            st.markdown("#### Monthly Spending Trend")
            df_monthly = df.set_index('date').resample('M')['amount'].sum().reset_index()
            fig_line = px.line(df_monthly, x='date', y='amount', title='Monthly Spending Trend')
            st.plotly_chart(fig_line)
        else:
            st.info("No transactions to display analytics.")
    
    with tabs[3]:
        st.header("Set and Track Budgets")
        with st.form("budget_form"):
            budget_category = st.text_input("Category")
            budget_amount = st.number_input("Budget Amount", min_value=0.0, format="%.2f")
            budget_month = st.selectbox("Month", [datetime.now().strftime('%Y-%m'), (datetime.now().replace(day=1) + timedelta(days=32)).strftime('%Y-%m')])
            submit_button = st.form_submit_button("Set Budget")
            if submit_button:
                add_budget(st.session_state.username, budget_category, budget_amount, budget_month)
                st.success("Budget set successfully!")
        
        st.markdown("---")
        st.markdown("#### Budget vs. Actual Spending")
        current_month = datetime.now().strftime('%Y-%m')
        budgets_df = get_budgets(st.session_state.username, current_month)
        transactions_df = get_transactions(st.session_state.username)
        
        if not budgets_df.empty and not transactions_df.empty:
            transactions_df['date'] = pd.to_datetime(transactions_df['date'])
            current_month_txns = transactions_df[transactions_df['date'].dt.strftime('%Y-%m') == current_month]
            spending_by_category = current_month_txns.groupby('category')['amount'].sum().reset_index()
            
            merged_df = pd.merge(budgets_df, spending_by_category, left_on='category', right_on='category', how='left').fillna(0)
            merged_df.rename(columns={'budget_amount': 'Budget', 'amount': 'Actual Spending'}, inplace=True)
            
            st.dataframe(merged_df[['category', 'Budget', 'Actual Spending']])
            
            for _, row in merged_df.iterrows():
                category = row['category']
                budget = row['Budget']
                actual = row['Actual Spending']
                st.write(f"**{category}**")
                if actual > budget:
                    st.error(f"⚠️ You are over budget by ${actual - budget:,.2f}!")
                st.progress(min(actual / budget, 1.0) if budget > 0 else 0.0)
        else:
            st.info("Please set a budget and add transactions.")

    with tabs[4]:
        st.header("Financial Goals")
        goals_df = get_goals(st.session_state.username)
        if not goals_df.empty:
            st.dataframe(goals_df, use_container_width=True)
        with st.form("goal_form"):
            goal_name = st.text_input("Goal Name")
            target_amount = st.number_input("Target Amount", min_value=0.0, format="%.2f")
            if st.form_submit_button("Add Goal"):
                add_goal(st.session_state.username, goal_name, target_amount)
                st.success("Goal added!")
                st.rerun()

    with tabs[5]:
        st.header("AI-Powered Suggestions")
        df = get_transactions(st.session_state.username)
        suggestions = ai_budget_suggestions(df)
        for s in suggestions:
            st.info(s)
    
    with tabs[6]:
        st.header("Your Achievements")
        ach_df = get_achievements(st.session_state.username)
        if not ach_df.empty:
            st.dataframe(ach_df, use_container_width=True)
        else:
            st.info("No achievements earned yet.")

    with tabs[7]:
        st.header("Set Recurring Transactions")
        with st.form("recurring_form"):
            t_type = st.selectbox("Type", ["Income", "Expense"], key="rec_type")
            category = st.text_input("Category", key="rec_cat")
            amount = st.number_input("Amount", min_value=0.0, format="%.2f", key="rec_amt")
            start_date = st.date_input("Start Date", key="rec_date")
            frequency = st.selectbox("Frequency", ["Daily", "Weekly", "Monthly"], key="rec_freq")
            description = st.text_input("Description", key="rec_desc")
            if st.form_submit_button("Add Recurring Transaction"):
                add_recurring_transaction(st.session_state.username, t_type, category, amount, str(start_date), frequency, description)
                st.success("Recurring transaction added!")
                st.rerun()
        st.markdown("---")
        st.subheader("Your Recurring Transactions")
        rec_df = get_recurring_transactions(st.session_state.username)
        if not rec_df.empty:
            st.dataframe(rec_df, use_container_width=True)
        else:
            st.info("No recurring transactions set yet.")

    with tabs[8]:
        st.header("Upload Receipt")
        if not TESS_AVAILABLE:
            st.warning("`pytesseract` or Tesseract binary not available. This feature will not work.")
        uploaded_file = st.file_uploader("Choose an image...", type=["png", "jpg", "jpeg"])
        if uploaded_file and TESS_AVAILABLE:
            amount = ocr_extract_amount(uploaded_file)
            st.success(f"Detected Amount: ${amount:.2f}")
            with st.form("receipt_form"):
                r_cat = st.text_input("Category", "Groceries")
                if st.form_submit_button("Add Receipt Transaction"):
                    add_transaction(st.session_state.username, "Expense", r_cat, amount, str(datetime.now().date()), "Receipt Upload")
                    st.success("Transaction added from receipt!")
                    st.rerun()

    with tabs[9]:
        st.header("Add Transaction via Voice")
        if not SR_AVAILABLE:
            st.warning("`SpeechRecognition` is not installed or available.")
        wav = st.file_uploader("Upload a voice note (.wav)", type=["wav"])
        if wav and SR_AVAILABLE:
            text = transcribe_wav(wav)
            if text:
                st.info(f"You said: {text}")
                parsed = parse_transaction_from_text(text)
                if parsed.get("amount") and parsed.get("category"):
                    with st.form("voice_form"):
                        st.write("Parsed transaction:")
                        st.write(parsed)
                        if st.form_submit_button("Add parsed transaction"):
                            add_transaction(st.session_state.username, parsed['type'], parsed['category'], parsed['amount'], str(datetime.now().date()), "Voice input")
                            st.success("Transaction added from voice!")
                            st.rerun()
                else:
                    st.warning("Could not parse transaction. Please be more specific.")

    with tabs[10]:
        st.header("Send a summary to my email")
        to_email = get_user_email(st.session_state.username)
        if to_email:
            df = get_transactions(st.session_state.username)
            if st.button("Send me a monthly summary"):
                total_income = df[df['type'] == 'Income']['amount'].sum()
                total_expenses = df[df['type'] == 'Expense']['amount'].sum()
                net = total_income - total_expenses
                body = f"Monthly Summary:\nIncome: ${total_income:,.2f}\nExpenses: ${total_expenses:,.2f}\nNet: ${net:,.2f}"
                ok, msg = send_email(to_email, "Monthly Financial Summary", body)
                if ok:
                    st.success("Email sent successfully!")
                else:
                    st.error(f"Failed to send email: {msg}")
        else:
            st.warning("Please add an email to your account to use this feature.")
    
    with tabs[11]:
        st.header("Investment Tracking")
        with st.form("investment_form"):
            asset_name = st.text_input("Asset Name (e.g., AAPL, BTC)")
            units = st.number_input("Number of Units/Shares", min_value=0.0, format="%.2f")
            purchase_price = st.number_input("Purchase Price (per unit)", min_value=0.0, format="%.2f")
            purchase_date = st.date_input("Purchase Date")
            if st.form_submit_button("Add Investment"):
                add_investment(st.session_state.username, asset_name, units, purchase_price, str(purchase_date))
                st.success("Investment added!")
                st.rerun()
        st.markdown("---")
        st.subheader("Your Investments")
        investments_df = get_investments(st.session_state.username)
        if not investments_df.empty:
            st.dataframe(investments_df, use_container_width=True)
        else:
            st.info("No investments recorded yet.")

    with tabs[12]:
        st.header("Debt Repayment Tracker")
        with st.form("debt_form"):
            debt_name = st.text_input("Debt Name (e.g., Student Loan)")
            total_amount = st.number_input("Total Debt Amount", min_value=0.0, format="%.2f")
            paid_amount = st.number_input("Amount Already Paid", min_value=0.0, format="%.2f")
            if st.form_submit_button("Add Debt"):
                add_debt(st.session_state.username, debt_name, total_amount, paid_amount, 0)
                st.success("Debt added!")
                st.rerun()
        st.markdown("---")
        st.subheader("Your Debts")
        debts_df = get_debts(st.session_state.username)
        if not debts_df.empty:
            st.dataframe(debts_df, use_container_width=True)
            debt_id_to_pay = st.selectbox("Select debt to make payment on", options=debts_df['id'].tolist(), format_func=lambda x: debts_df[debts_df['id'] == x]['debt_name'].iloc[0])
            payment_amount = st.number_input("Payment Amount", min_value=0.0, format="%.2f", key="payment_amount")
            if st.button("Record Payment"):
                update_debt_payment(debt_id_to_pay, payment_amount)
                st.success(f"Payment of ${payment_amount} recorded!")
                st.rerun()
        else:
            st.info("No debts recorded yet.")

    with tabs[13]:
        st.header("Financial Forecasting")
        df = get_transactions(st.session_state.username)
        
        st.markdown("#### Predictive Spending Analysis")
        prediction_text = get_spending_prediction(df)
        st.info(prediction_text)

        st.markdown("---")
        st.markdown("#### Income and Expense Forecasting")
        if not df.empty:
            df['date'] = pd.to_datetime(df['date'])
            monthly_totals = df.groupby([df['date'].dt.to_period('M'), 'type'])['amount'].sum().unstack(fill_value=0)
            avg_income = monthly_totals['Income'].mean()
            avg_expense = monthly_totals['Expense'].mean()
            
            forecast_months = st.slider("Forecast for the next X months", 1, 12, 6)
            forecast_data = []
            
            for i in range(forecast_months):
                forecast_month = (datetime.now().replace(day=1) + timedelta(days=32 * i)).strftime('%Y-%m')
                forecast_data.append({
                    'Month': forecast_month,
                    'Projected Income': avg_income,
                    'Projected Expenses': avg_expense,
                    'Projected Cash Flow': avg_income - avg_expense
                })
            
            forecast_df = pd.DataFrame(forecast_data)
            st.dataframe(forecast_df)
            
            fig = px.line(forecast_df, x='Month', y=['Projected Income', 'Projected Expenses'], title='Income vs. Expense Forecast')
            st.plotly_chart(fig)
            
            fig_cash_flow = px.line(forecast_df, x='Month', y='Projected Cash Flow', title='Projected Cash Flow')
            st.plotly_chart(fig_cash_flow)