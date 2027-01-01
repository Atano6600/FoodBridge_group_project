"""Food Donation Management System - Flask application.

This student-friendly version uses Flask + direct MySQL SQL queries.
No ORM is used. It implements all nine FoodBridge project features using
simple routes, validation helpers, transactions and relational tables.
"""

import os
import re
import secrets
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from functools import wraps
from hmac import compare_digest

import mysql.connector
from dotenv import load_dotenv
from flask import (
    Flask, abort, flash, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import close_db, execute, get_db, query_all, query_one

load_dotenv()

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY", "change-this-secret-before-deployment"),
    DB_HOST=os.getenv("DB_HOST", "127.0.0.1"),
    DB_PORT=int(os.getenv("DB_PORT", "3306")),
    DB_USER=os.getenv("DB_USER", "root"),
    DB_PASSWORD=os.getenv("DB_PASSWORD", ""),
    DB_NAME=os.getenv("DB_NAME", "food_donation_db"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "0") == "1",
)
app.teardown_appcontext(close_db)

DONOR_TYPES = {"restaurant", "cafeteria", "other"}
TIME_SLOTS = [
    "Morning (08:00-12:00)",
    "Afternoon (12:00-16:00)",
    "Evening (16:00-20:00)",
]
VOLUNTEER_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
VOLUNTEER_TIME_OPTIONS = ("Morning", "Afternoon", "Evening")
VOLUNTEER_SKILL_OPTIONS = (
    "Food handling", "Packing", "Driving", "Distribution",
    "Inventory", "Food sorting", "First aid", "Other",
)
SLOT_AVAILABILITY_NAMES = {
    "Morning (08:00-12:00)": "Morning",
    "Afternoon (12:00-16:00)": "Afternoon",
    "Evening (16:00-20:00)": "Evening",
}


# ---------------------------------------------------------------------------
# Small helper functions
# ---------------------------------------------------------------------------


def csrf_token():
    """Create or return the CSRF token used by HTML forms."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def form_decimal(form, field_name):
    """Read a safe decimal form value with at most two decimal places."""
    try:
        value = Decimal((form.get(field_name, "") or "").strip())
    except (InvalidOperation, AttributeError, TypeError):
        return None
    if not value.is_finite() or value.as_tuple().exponent < -2:
        return None
    return value


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def protect_post_requests():
    """Reject POST requests that do not contain the session's CSRF token."""
    if request.method == "POST":
        sent_token = request.form.get("csrf_token", "")
        saved_token = session.get("csrf_token", "")
        if not sent_token or not saved_token or not compare_digest(sent_token, saved_token):
            abort(400, description="The form security token was missing or expired. Please go back and try again.")


@app.context_processor
def add_template_values():
    return {
        "signed_in_name": session.get("user_name"),
        "signed_in_role": session.get("role"),
        "today": date.today(),
    }


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def donor_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("role") != "donor":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def recipient_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("role") != "recipient":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def read_donor_form(form):
    return {
        "name": form.get("name", "").strip(),
        "organization_type": form.get("organization_type", "").strip().lower(),
        "email": form.get("email", "").strip().lower(),
        "phone": form.get("phone", "").strip(),
        "address": form.get("address", "").strip(),
        "contact_person": form.get("contact_person", "").strip(),
    }


def donor_form_error(data):
    if not data["name"] or not data["email"] or not data["contact_person"]:
        return "Organization name, email and contact person are required."
    if "@" not in data["email"] or "." not in data["email"].split("@")[-1]:
        return "Please enter a valid email address."
    if data["organization_type"] not in DONOR_TYPES:
        return "Choose restaurant, cafeteria or other organization."
    return None


def get_donor_organization(organization_id):
    return query_one(
        """SELECT organization_id, name, organization_type, email, phone, address,
                  contact_person, verification_status, account_status, created_at
           FROM ORGANIZATION
           WHERE organization_id = %s
             AND organization_type IN ('restaurant', 'cafeteria', 'other')""",
        (organization_id,),
    )


def create_donor_account(data, password):
    """Create an organization and its first donor login in one transaction."""
    connection = get_db()
    cursor = connection.cursor()
    try:
        connection.start_transaction()
        cursor.execute(
            """INSERT INTO ORGANIZATION
               (name, organization_type, email, phone, address, contact_person,
                verification_status, account_status)
               VALUES (%s, %s, %s, %s, %s, %s, 'pending', 'active')""",
            (data["name"], data["organization_type"], data["email"], data["phone"],
             data["address"], data["contact_person"]),
        )
        organization_id = cursor.lastrowid
        cursor.execute(
            """INSERT INTO `USER`
               (organization_id, name, email, password_hash, role, status)
               VALUES (%s, %s, %s, %s, 'donor', 'active')""",
            (organization_id, data["contact_person"], data["email"], generate_password_hash(password)),
        )
        connection.commit()
        return organization_id
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()



def read_volunteer_registration(form):
    """Normalize the public volunteer application form."""
    return {
        "name": form.get("name", "").strip(),
        "email": form.get("email", "").strip().lower(),
        "phone": form.get("phone", "").strip(),
        "address": form.get("address", "").strip(),
        "available_days": list(dict.fromkeys(form.getlist("available_days"))),
        "working_hour": list(dict.fromkeys(form.getlist("working_hour"))),
        "skills": list(dict.fromkeys(form.getlist("skills"))),
    }


def volunteer_registration_error(data, form):
    """Validate public volunteer registration without accepting arbitrary choices."""
    if not data["name"] or len(data["name"]) > 120:
        return "Enter your full name (up to 120 characters)."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", data["email"]) or len(data["email"]) > 150:
        return "Enter a valid email address (up to 150 characters)."
    phone_digits = re.sub(r"\D", "", data["phone"])
    if (not data["phone"] or len(data["phone"]) > 30
            or not re.fullmatch(r"[0-9+\-().\s]+", data["phone"])
            or not 7 <= len(phone_digits) <= 15):
        return "Enter a valid contact number with 7 to 15 digits."
    if not data["address"] or len(data["address"]) > 255:
        return "Enter your area or address (up to 255 characters)."

    if not data["available_days"]:
        return "Choose at least one day when you are available."
    if any(day not in VOLUNTEER_DAYS for day in data["available_days"]):
        return "One or more selected availability days are invalid."
    if not data["working_hour"]:
        return "Choose at least one available time slot."
    if any(slot not in VOLUNTEER_TIME_OPTIONS for slot in data["working_hour"]):
        return "One or more selected time slots are invalid."
    if any(skill not in VOLUNTEER_SKILL_OPTIONS for skill in data["skills"]):
        return "One or more selected skills are invalid."
    if form.get("confirm_information") != "yes":
        return "Please confirm that the information you entered is correct."
    return None


def volunteer_availability_error(volunteer, assignment_date, time_slot):
    """Return a user-facing reason when a volunteer is not available for a slot."""
    available_days = {
        item.strip().casefold()
        for item in (volunteer.get("available_days") or "").split(",")
        if item.strip()
    }
    available_hours = {
        item.strip().split(" ", 1)[0].casefold()
        for item in (volunteer.get("working_hour") or "").split(",")
        if item.strip()
    }
    selected_day = assignment_date.strftime("%A")
    selected_hour = SLOT_AVAILABILITY_NAMES.get(time_slot, "")

    if selected_day.casefold() not in available_days:
        return f"{volunteer['name']} is not marked as available on {selected_day}."
    if selected_hour.casefold() not in available_hours:
        return f"{volunteer['name']} is not marked as available for the {selected_hour.lower()} time slot."
    return None



def assignment_form_data():
    volunteers = query_all(
        """SELECT volunteer_id, name, email, phone, available_days, working_hour
           FROM VOLUNTEER
           WHERE volunteer_status = 'approved'
           ORDER BY name"""
    )
    locations = query_all(
        """SELECT location_id, location_name, area, status
           FROM LOCATION
           WHERE status <> 'closed'
           ORDER BY location_name"""
    )
    return volunteers, locations


def available_allocations():
    return query_all(
        """SELECT a.allocation_id, a.allocated_quantity,
                  COALESCE(pickup_totals.collected_total, 0) AS collected_total,
                  (a.allocated_quantity - COALESCE(pickup_totals.collected_total, 0)) AS remaining_quantity,
                  dr.request_id, fl.food_name, fl.unit, donor.name AS donor_name
           FROM ALLOCATION a
           JOIN DONATION_REQUEST dr ON dr.request_id = a.request_id
           JOIN FOOD_LISTING fl ON fl.listing_id = dr.listing_id
           JOIN ORGANIZATION donor ON donor.organization_id = fl.organization_id
           LEFT JOIN (
               SELECT allocation_id, SUM(collected_quantity) AS collected_total
               FROM PICKUP WHERE status = 'successful' GROUP BY allocation_id
           ) AS pickup_totals ON pickup_totals.allocation_id = a.allocation_id
           WHERE dr.status = 'approved'
             AND a.allocated_quantity > COALESCE(pickup_totals.collected_total, 0)
             AND NOT EXISTS (
                 SELECT 1 FROM PICKUP pending
                 WHERE pending.allocation_id = a.allocation_id AND pending.status = 'scheduled'
             )
           ORDER BY a.allocated_at DESC"""
    )


def pickup_time_matches_slot(scheduled_at, time_slot):
    """A pickup assigned to a volunteer must fall inside that assignment's time slot."""
    if time_slot == "Morning (08:00-12:00)":
        return time(8, 0) <= scheduled_at.time() < time(12, 0)
    if time_slot == "Afternoon (12:00-16:00)":
        return time(12, 0) <= scheduled_at.time() < time(16, 0)
    if time_slot == "Evening (16:00-20:00)":
        return time(16, 0) <= scheduled_at.time() < time(20, 0)
    return False


def parse_scheduled_datetime(value):
    try:
        scheduled_at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if scheduled_at <= datetime.now():
        return None
    return scheduled_at


# ---------------------------------------------------------------------------
# Public pages and authentication
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = query_one(
            """SELECT user_id, organization_id, name, email, password_hash, role, status
               FROM `USER` WHERE email = %s LIMIT 1""",
            (email,),
        )
        if user and user["status"] == "active" and check_password_hash(user["password_hash"], password):
            if user["role"] in {"donor", "recipient"} and user["organization_id"]:
                organization = query_one(
                    "SELECT account_status FROM ORGANIZATION WHERE organization_id = %s",
                    (user["organization_id"],),
                )
                if not organization or organization["account_status"] != "active":
                    flash("This organization account is inactive. Please contact the administrator.", "danger")
                    return render_template("login.html")
            session.clear()
            session["user_id"] = user["user_id"]
            session["organization_id"] = user["organization_id"]
            session["user_name"] = user["name"]
            session["role"] = user["role"]
            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(url_for("dashboard"))
        flash("Email or password is incorrect, or the account is inactive.", "danger")

    return render_template("login.html")


@app.route("/register/donor", methods=["GET", "POST"])
def register_donor():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        data = read_donor_form(request.form)
        error = donor_form_error(data)
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if error:
            flash(error, "danger")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "danger")
        elif password != confirm_password:
            flash("The passwords do not match.", "danger")
        else:
            duplicate = query_one(
                """SELECT organization_id FROM ORGANIZATION WHERE email = %s
                   UNION SELECT user_id FROM `USER` WHERE email = %s LIMIT 1""",
                (data["email"], data["email"]),
            )
            if duplicate:
                flash("That email address is already registered.", "danger")
            else:
                try:
                    create_donor_account(data, password)
                    flash("Your donor profile has been registered. It is pending administrator verification.", "success")
                    return redirect(url_for("login"))
                except mysql.connector.IntegrityError:
                    flash("That email address is already in use.", "danger")

    return render_template("donor_form.html", donor=None, page_title="Register as a donor", public_form=True)



@app.route("/register/volunteer", methods=["GET", "POST"])
def register_volunteer():
    """Public, phone-friendly volunteer application. New applications require admin approval."""
    if request.method == "POST":
        # A hidden honeypot field filters basic automated form submissions.
        if request.form.get("website", "").strip():
            flash("Your application has been received and is awaiting review.", "success")
            return redirect(url_for("register_volunteer"))

        data = read_volunteer_registration(request.form)
        error = volunteer_registration_error(data, request.form)
        if error:
            flash(error, "danger")
        else:
            duplicate = query_one(
                """SELECT volunteer_id AS record_id FROM VOLUNTEER WHERE email=%s
                   UNION ALL
                   SELECT user_id AS record_id FROM `USER` WHERE email=%s
                   LIMIT 1""",
                (data["email"], data["email"]),
            )
            if duplicate:
                flash("This email address is already registered. If you have applied before, please contact FoodBridge.", "danger")
            else:
                connection = get_db()
                cursor = connection.cursor()
                try:
                    connection.start_transaction()
                    cursor.execute(
                        """INSERT INTO VOLUNTEER
                           (name, email, phone, address, working_hour, available_days, volunteer_status)
                           VALUES (%s, %s, %s, %s, %s, %s, 'pending')""",
                        (
                            data["name"], data["email"], data["phone"], data["address"],
                            ", ".join(data["working_hour"]), ", ".join(data["available_days"]),
                        ),
                    )
                    volunteer_id = cursor.lastrowid
                    if data["skills"]:
                        cursor.executemany(
                            "INSERT INTO VOLUNTEER_SKILLS (volunteer_id, skill) VALUES (%s, %s)",
                            [(volunteer_id, skill) for skill in data["skills"]],
                        )
                    connection.commit()
                    flash(
                        "Thank you! Your volunteer application has been submitted. It will appear after an administrator reviews it.",
                        "success",
                    )
                    return redirect(url_for("register_volunteer"))
                except mysql.connector.IntegrityError:
                    connection.rollback()
                    flash("This email address has already been used for a volunteer application.", "danger")
                except Exception:
                    connection.rollback()
                    app.logger.exception("Unable to save a public volunteer application")
                    flash("We could not submit your application right now. Please try again later.", "danger")
                finally:
                    cursor.close()

    return render_template(
        "volunteer_register.html",
        volunteer_days=VOLUNTEER_DAYS,
        volunteer_time_options=VOLUNTEER_TIME_OPTIONS,
        volunteer_skills=VOLUNTEER_SKILL_OPTIONS,
    )



@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@app.route("/dashboard")
@login_required
def dashboard():
    role = session.get("role")
    if role == "admin":
        stats = {
            "donors": query_one("SELECT COUNT(*) AS total FROM ORGANIZATION WHERE organization_type IN ('restaurant','cafeteria','other') AND account_status='active'")["total"],
            "pending_donors": query_one("SELECT COUNT(*) AS total FROM ORGANIZATION WHERE organization_type IN ('restaurant','cafeteria','other') AND verification_status='pending'")["total"],
            "recipients": query_one("SELECT COUNT(*) AS total FROM ORGANIZATION WHERE organization_type IN ('charity','shelter','recipient_other') AND account_status='active'")["total"],
            "pending_recipients": query_one("SELECT COUNT(*) AS total FROM ORGANIZATION WHERE organization_type IN ('charity','shelter','recipient_other') AND verification_status='pending'")["total"],
            "approved_volunteers": query_one("SELECT COUNT(*) AS total FROM VOLUNTEER WHERE volunteer_status='approved'")["total"],
            "pending_volunteers": query_one("SELECT COUNT(*) AS total FROM VOLUNTEER WHERE volunteer_status='pending'")["total"],
            "active_assignments": query_one("SELECT COUNT(*) AS total FROM VOLUNTEER_ASSIGNMENT WHERE status='active' AND assignment_date>=CURDATE()")["total"],
            "scheduled_pickups": query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE status='scheduled'")["total"],
            "successful_pickups": query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE status='successful'")["total"],
            "food_collected": query_one("SELECT COALESCE(SUM(collected_quantity),0) AS total FROM PICKUP WHERE status='successful'")["total"],
            "pending_requests": query_one("SELECT COUNT(*) AS total FROM DONATION_REQUEST WHERE status='pending'")["total"],
        }
        recent_pickups = query_all(
            """SELECT p.pickup_id,p.scheduled_at,p.status,l.location_name,fl.food_name,
                      donor.name AS donor_name,fl.unit
               FROM PICKUP p JOIN LOCATION l ON l.location_id=p.location_id
               JOIN ALLOCATION a ON a.allocation_id=p.allocation_id
               JOIN DONATION_REQUEST dr ON dr.request_id=a.request_id
               JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
               JOIN ORGANIZATION donor ON donor.organization_id=fl.organization_id
               ORDER BY p.scheduled_at DESC LIMIT 5"""
        )
        return render_template("dashboard.html", stats=stats, recent_pickups=recent_pickups)

    if role in {"donor", "recipient"}:
        organization = query_one(
            "SELECT organization_id,name,organization_type,email,phone,address,contact_person,verification_status,account_status FROM ORGANIZATION WHERE organization_id=%s",
            (session.get("organization_id"),),
        )
        return render_template("dashboard.html", organization=organization)
    abort(403)


# ---------------------------------------------------------------------------
# Volunteer applications and approval
# ---------------------------------------------------------------------------


@app.route("/volunteers")
@admin_required
def volunteers():
    status_filter = request.args.get("status", "all")
    if status_filter not in {"all", "pending", "approved", "inactive"}:
        status_filter = "all"
    search = request.args.get("q", "").strip()
    sql = """SELECT v.volunteer_id, v.name, v.email, v.phone, v.address,
                    v.working_hour, v.available_days, v.volunteer_status,
                    (SELECT GROUP_CONCAT(vs.skill ORDER BY vs.skill SEPARATOR ', ')
                     FROM VOLUNTEER_SKILLS vs
                     WHERE vs.volunteer_id = v.volunteer_id) AS skills
             FROM VOLUNTEER v
             WHERE 1=1"""
    params = []
    if status_filter != "all":
        sql += " AND v.volunteer_status = %s"
        params.append(status_filter)
    if search:
        sql += " AND (v.name LIKE %s OR v.email LIKE %s OR v.phone LIKE %s OR v.address LIKE %s)"
        like_value = f"%{search}%"
        params.extend([like_value, like_value, like_value, like_value])
    sql += """ ORDER BY CASE v.volunteer_status
                   WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, v.name"""
    volunteer_rows = query_all(sql, tuple(params))
    pending_count = query_one(
        "SELECT COUNT(*) AS total FROM VOLUNTEER WHERE volunteer_status='pending'"
    )["total"]
    return render_template(
        "volunteers.html",
        volunteers=volunteer_rows,
        search=search,
        status_filter=status_filter,
        pending_count=pending_count,
    )


@app.route("/volunteers/<int:volunteer_id>/edit", methods=["GET", "POST"])
@admin_required
def volunteer_edit(volunteer_id):
    volunteer = query_one("SELECT * FROM VOLUNTEER WHERE volunteer_id=%s", (volunteer_id,))
    if not volunteer:
        abort(404)
    skills = query_all("SELECT skill FROM VOLUNTEER_SKILLS WHERE volunteer_id=%s ORDER BY skill", (volunteer_id,))
    selected_skills = [row["skill"] for row in skills]
    selected_days = [item.strip() for item in (volunteer.get("available_days") or "").split(",") if item.strip()]
    selected_hours = [item.strip() for item in (volunteer.get("working_hour") or "").split(",") if item.strip()]
    if request.method == "POST":
        data = read_volunteer_registration(request.form)
        selected_days = data["available_days"]
        selected_hours = data["working_hour"]
        error = volunteer_registration_error(data, request.form)
        if error == "Please confirm that the information you entered is correct.":
            error = None
        duplicate = query_one(
            """SELECT volunteer_id AS record_id FROM VOLUNTEER WHERE email=%s AND volunteer_id<>%s
               UNION ALL SELECT user_id AS record_id FROM `USER` WHERE email=%s LIMIT 1""",
            (data["email"], volunteer_id, data["email"]),
        )
        if duplicate:
            error = "That email address is already used by another account."
        if error:
            flash(error, "danger")
        else:
            connection = get_db(); cursor = connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute(
                    """UPDATE VOLUNTEER SET name=%s,email=%s,phone=%s,address=%s,working_hour=%s,available_days=%s
                       WHERE volunteer_id=%s""",
                    (data["name"],data["email"],data["phone"],data["address"],", ".join(data["working_hour"]),", ".join(data["available_days"]),volunteer_id),
                )
                cursor.execute("DELETE FROM VOLUNTEER_SKILLS WHERE volunteer_id=%s", (volunteer_id,))
                if data["skills"]:
                    cursor.executemany("INSERT INTO VOLUNTEER_SKILLS(volunteer_id,skill) VALUES(%s,%s)", [(volunteer_id,skill) for skill in data["skills"]])
                connection.commit()
                flash("Volunteer profile and availability updated.", "success")
                return redirect(url_for("volunteers"))
            except Exception:
                connection.rollback(); raise
            finally:
                cursor.close()
        selected_skills = data["skills"]
    else:
        data = None
    return render_template(
        "volunteer_edit.html", volunteer=volunteer, selected_skills=selected_skills,
        volunteer_days=VOLUNTEER_DAYS, volunteer_time_options=VOLUNTEER_TIME_OPTIONS,
        volunteer_skills=VOLUNTEER_SKILL_OPTIONS,
    )


@app.post("/volunteers/<int:volunteer_id>/approve")
@admin_required
def volunteer_approve(volunteer_id):
    volunteer = query_one(
        "SELECT volunteer_id, name, volunteer_status FROM VOLUNTEER WHERE volunteer_id=%s",
        (volunteer_id,),
    )
    if not volunteer:
        abort(404)
    if volunteer["volunteer_status"] == "approved":
        flash(f"{volunteer['name']} is already approved.", "info")
    else:
        execute(
            "UPDATE VOLUNTEER SET volunteer_status='approved' WHERE volunteer_id=%s",
            (volunteer_id,),
        )
        flash(f"{volunteer['name']} has been approved and can now be assigned.", "success")
    return redirect(url_for("volunteers"))


@app.post("/volunteers/<int:volunteer_id>/deactivate")
@admin_required
def volunteer_deactivate(volunteer_id):
    volunteer = query_one(
        "SELECT volunteer_id, name, volunteer_status FROM VOLUNTEER WHERE volunteer_id=%s",
        (volunteer_id,),
    )
    if not volunteer:
        abort(404)
    active_assignments = query_one(
        """SELECT COUNT(*) AS total FROM VOLUNTEER_ASSIGNMENT
           WHERE volunteer_id=%s AND status='active' AND assignment_date >= CURDATE()""",
        (volunteer_id,),
    )["total"]
    if active_assignments:
        flash(
            f"{volunteer['name']} has {active_assignments} active upcoming assignment(s). Cancel or complete them before deactivation.",
            "warning",
        )
    else:
        execute(
            "UPDATE VOLUNTEER SET volunteer_status='inactive' WHERE volunteer_id=%s",
            (volunteer_id,),
        )
        flash(f"{volunteer['name']} has been marked inactive.", "success")
    return redirect(url_for("volunteers"))



# ---------------------------------------------------------------------------
# Feature 1: Donor Registration and Management
# ---------------------------------------------------------------------------


@app.route("/donors")
@admin_required
def donors():
    search = request.args.get("q", "").strip()
    sql = """SELECT organization_id, name, organization_type, email, phone,
                    contact_person, verification_status, account_status, created_at,
                    (SELECT COUNT(*) FROM FOOD_LISTING fl
                     WHERE fl.organization_id = ORGANIZATION.organization_id) AS listing_count
             FROM ORGANIZATION
             WHERE organization_type IN ('restaurant', 'cafeteria', 'other')"""
    params = []
    if search:
        sql += " AND (name LIKE %s OR email LIKE %s OR contact_person LIKE %s)"
        like_value = f"%{search}%"
        params.extend([like_value, like_value, like_value])
    sql += " ORDER BY created_at DESC"
    donor_rows = query_all(sql, tuple(params))
    return render_template("donors.html", donors=donor_rows, search=search)


@app.route("/donors/new", methods=["GET", "POST"])
@admin_required
def donor_new():
    if request.method == "POST":
        data = read_donor_form(request.form)
        error = donor_form_error(data)
        password = request.form.get("password", "")
        if error:
            flash(error, "danger")
        elif len(password) < 8:
            flash("A temporary login password of at least 8 characters is required.", "danger")
        else:
            duplicate = query_one(
                """SELECT organization_id FROM ORGANIZATION WHERE email = %s
                   UNION SELECT user_id FROM `USER` WHERE email = %s LIMIT 1""",
                (data["email"], data["email"]),
            )
            if duplicate:
                flash("That email address is already registered.", "danger")
            else:
                try:
                    create_donor_account(data, password)
                    flash("Donor organization and login account created.", "success")
                    return redirect(url_for("donors"))
                except mysql.connector.IntegrityError:
                    flash("Could not create donor. Check whether the email is already used.", "danger")
    return render_template("donor_form.html", donor=None, page_title="Add donor organization", public_form=False)


@app.route("/donors/<int:organization_id>/edit", methods=["GET", "POST"])
@admin_required
def donor_edit(organization_id):
    donor = get_donor_organization(organization_id)
    if not donor:
        abort(404)

    if request.method == "POST":
        data = read_donor_form(request.form)
        error = donor_form_error(data)
        verification_status = request.form.get("verification_status", "pending")
        account_status = request.form.get("account_status", "active")
        if verification_status not in {"pending", "approved", "rejected"}:
            error = "Choose a valid verification status."
        if account_status not in {"active", "inactive"}:
            error = "Choose a valid account status."
        if error:
            flash(error, "danger")
        else:
            duplicate = query_one(
                """SELECT organization_id FROM ORGANIZATION
                   WHERE email = %s AND organization_id <> %s
                   UNION SELECT user_id FROM `USER`
                   WHERE email = %s AND (organization_id IS NULL OR organization_id <> %s) LIMIT 1""",
                (data["email"], organization_id, data["email"], organization_id),
            )
            if duplicate:
                flash("That email address is already used by another account.", "danger")
            else:
                connection = get_db()
                cursor = connection.cursor()
                try:
                    connection.start_transaction()
                    cursor.execute(
                        """UPDATE ORGANIZATION SET name=%s, organization_type=%s, email=%s,
                                  phone=%s, address=%s, contact_person=%s,
                                  verification_status=%s, account_status=%s
                           WHERE organization_id=%s""",
                        (data["name"], data["organization_type"], data["email"], data["phone"],
                         data["address"], data["contact_person"], verification_status,
                         account_status, organization_id),
                    )
                    cursor.execute(
                        """UPDATE `USER` SET name=%s, email=%s, status=%s
                           WHERE organization_id=%s AND role='donor'""",
                        (data["contact_person"], data["email"], account_status, organization_id),
                    )
                    connection.commit()
                    flash("Donor profile updated.", "success")
                    return redirect(url_for("donors"))
                except Exception:
                    connection.rollback()
                    raise
                finally:
                    cursor.close()

    return render_template("donor_form.html", donor=donor, page_title="Edit donor profile", public_form=False)


@app.post("/donors/<int:organization_id>/toggle-status")
@admin_required
def donor_toggle_status(organization_id):
    donor = get_donor_organization(organization_id)
    if not donor:
        abort(404)
    new_status = "inactive" if donor["account_status"] == "active" else "active"
    connection = get_db()
    cursor = connection.cursor()
    try:
        connection.start_transaction()
        cursor.execute("UPDATE ORGANIZATION SET account_status=%s WHERE organization_id=%s", (new_status, organization_id))
        cursor.execute("UPDATE `USER` SET status=%s WHERE organization_id=%s AND role='donor'", (new_status, organization_id))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
    flash(f"Donor account {new_status}.", "success")
    return redirect(url_for("donors"))


@app.post("/donors/<int:organization_id>/delete")
@admin_required
def donor_delete(organization_id):
    donor = get_donor_organization(organization_id)
    if not donor:
        abort(404)
    linked_listings = query_one(
        "SELECT COUNT(*) AS total FROM FOOD_LISTING WHERE organization_id=%s",
        (organization_id,),
    )["total"]
    linked_pledges = query_one(
        "SELECT COUNT(*) AS total FROM MONEY_DONATION WHERE donor_organization_id=%s",
        (organization_id,),
    )["total"]
    if linked_listings or linked_pledges:
        flash("This donor has food listings or money-pledge history. Deactivate the profile instead so related records remain intact.", "warning")
    else:
        execute("DELETE FROM ORGANIZATION WHERE organization_id=%s", (organization_id,))
        flash("Donor organization and its login account were deleted.", "success")
    return redirect(url_for("donors"))


@app.route("/my-profile", methods=["GET", "POST"])
@donor_required
def my_profile():
    organization_id = session.get("organization_id")
    donor = get_donor_organization(organization_id)
    if not donor:
        abort(404)

    if request.method == "POST":
        data = read_donor_form(request.form)
        error = donor_form_error(data)
        if error:
            flash(error, "danger")
        else:
            duplicate = query_one(
                """SELECT organization_id FROM ORGANIZATION
                   WHERE email=%s AND organization_id<>%s
                   UNION SELECT user_id FROM `USER`
                   WHERE email=%s AND (organization_id IS NULL OR organization_id<>%s) LIMIT 1""",
                (data["email"], organization_id, data["email"], organization_id),
            )
            if duplicate:
                flash("That email address is already used by another account.", "danger")
            else:
                connection = get_db()
                cursor = connection.cursor()
                try:
                    connection.start_transaction()
                    cursor.execute(
                        """UPDATE ORGANIZATION SET name=%s, organization_type=%s, email=%s,
                                  phone=%s, address=%s, contact_person=%s
                           WHERE organization_id=%s""",
                        (data["name"], data["organization_type"], data["email"], data["phone"],
                         data["address"], data["contact_person"], organization_id),
                    )
                    cursor.execute(
                        "UPDATE `USER` SET name=%s, email=%s WHERE user_id=%s",
                        (data["contact_person"], data["email"], session["user_id"]),
                    )
                    connection.commit()
                    session["user_name"] = data["contact_person"]
                    flash("Your donor profile has been updated.", "success")
                    return redirect(url_for("my_profile"))
                except Exception:
                    connection.rollback()
                    raise
                finally:
                    cursor.close()

    return render_template("my_profile.html", donor=donor)


# ---------------------------------------------------------------------------
# Feature 5: Location Management and Volunteer Assignment
# ---------------------------------------------------------------------------


@app.route("/assignments")
@admin_required
def assignments():
    status_filter = request.args.get("status", "all")
    sql = """SELECT va.assignment_id, va.assignment_date, va.time_slot, va.status,
                    v.name AS volunteer_name, v.email AS volunteer_email,
                    l.location_name, l.area
             FROM VOLUNTEER_ASSIGNMENT va
             JOIN VOLUNTEER v ON v.volunteer_id = va.volunteer_id
             JOIN LOCATION l ON l.location_id = va.location_id"""
    params = []
    if status_filter in {"active", "completed", "cancelled"}:
        sql += " WHERE va.status = %s"
        params.append(status_filter)
    sql += " ORDER BY va.assignment_date DESC, va.assignment_id DESC"
    assignment_rows = query_all(sql, tuple(params))
    return render_template("assignments.html", assignments=assignment_rows, status_filter=status_filter)


@app.route("/assignments/new", methods=["GET", "POST"])
@admin_required
def assignment_new():
    volunteers, locations = assignment_form_data()
    if request.method == "POST":
        volunteer_id = request.form.get("volunteer_id", type=int)
        location_id = request.form.get("location_id", type=int)
        assignment_date = request.form.get("assignment_date", "")
        time_slot = request.form.get("time_slot", "")
        try:
            parsed_date = date.fromisoformat(assignment_date)
        except ValueError:
            parsed_date = None

        if not volunteer_id or not location_id or not parsed_date or time_slot not in TIME_SLOTS:
            flash("Complete all assignment fields using a valid date and time slot.", "danger")
        elif parsed_date < date.today():
            flash("An assignment cannot be created for a past date.", "danger")
        else:
            volunteer = query_one(
                """SELECT volunteer_id, name, available_days, working_hour
                   FROM VOLUNTEER
                   WHERE volunteer_id=%s AND volunteer_status='approved'""",
                (volunteer_id,),
            )
            location = query_one(
                "SELECT location_id, status FROM LOCATION WHERE location_id=%s",
                (location_id,),
            )
            availability_error = volunteer_availability_error(volunteer, parsed_date, time_slot) if volunteer else None
            if not volunteer:
                flash("Only approved volunteers can be assigned.", "danger")
            elif availability_error:
                flash(availability_error, "danger")
            elif query_one(
                """SELECT assignment_id FROM VOLUNTEER_ASSIGNMENT
                   WHERE volunteer_id=%s AND assignment_date=%s
                     AND time_slot=%s AND status='active'""",
                (volunteer_id, parsed_date, time_slot),
            ):
                flash("This volunteer already has an active assignment for that date and time slot.", "danger")
            elif not location or location["status"] == "closed":
                flash("Choose an available location. Closed locations cannot receive assignments.", "danger")
            else:
                try:
                    execute(
                        """INSERT INTO VOLUNTEER_ASSIGNMENT
                           (volunteer_id, location_id, assignment_date, time_slot,
                            status, assigned_by_user_id)
                           VALUES (%s, %s, %s, %s, 'active', %s)""",
                        (volunteer_id, location_id, parsed_date, time_slot, session["user_id"]),
                    )
                    flash("Volunteer assignment created.", "success")
                    return redirect(url_for("assignments"))
                except mysql.connector.IntegrityError:
                    flash("This location already has an active volunteer for that date and time slot.", "danger")

    return render_template("assignment_form.html", assignment=None, volunteers=volunteers,
                           locations=locations, time_slots=TIME_SLOTS, page_title="Assign a volunteer")


@app.route("/assignments/<int:assignment_id>/edit", methods=["GET", "POST"])
@admin_required
def assignment_edit(assignment_id):
    assignment = query_one(
        "SELECT * FROM VOLUNTEER_ASSIGNMENT WHERE assignment_id=%s",
        (assignment_id,),
    )
    if not assignment:
        abort(404)
    if assignment["status"] != "active":
        flash("Only active assignments can be edited. Historical assignments are kept for records.", "warning")
        return redirect(url_for("assignments"))
    linked_pickups = query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE assignment_id=%s", (assignment_id,))["total"]
    if linked_pickups:
        flash("This assignment is already linked to a pickup record. Keep it unchanged so the collection history stays accurate.", "warning")
        return redirect(url_for("assignments"))

    volunteers, locations = assignment_form_data()
    if request.method == "POST":
        volunteer_id = request.form.get("volunteer_id", type=int)
        location_id = request.form.get("location_id", type=int)
        assignment_date = request.form.get("assignment_date", "")
        time_slot = request.form.get("time_slot", "")
        try:
            parsed_date = date.fromisoformat(assignment_date)
        except ValueError:
            parsed_date = None

        if not volunteer_id or not location_id or not parsed_date or time_slot not in TIME_SLOTS:
            flash("Complete all assignment fields using a valid date and time slot.", "danger")
        elif parsed_date < date.today():
            flash("An assignment cannot be moved to a past date.", "danger")
        else:
            volunteer = query_one(
                """SELECT volunteer_id, name, available_days, working_hour
                   FROM VOLUNTEER
                   WHERE volunteer_id=%s AND volunteer_status='approved'""",
                (volunteer_id,),
            )
            location = query_one("SELECT location_id, status FROM LOCATION WHERE location_id=%s", (location_id,))
            availability_error = volunteer_availability_error(volunteer, parsed_date, time_slot) if volunteer else None
            if not volunteer:
                flash("Choose an approved volunteer.", "danger")
            elif availability_error:
                flash(availability_error, "danger")
            elif query_one(
                """SELECT assignment_id FROM VOLUNTEER_ASSIGNMENT
                   WHERE volunteer_id=%s AND assignment_date=%s
                     AND time_slot=%s AND status='active' AND assignment_id<>%s""",
                (volunteer_id, parsed_date, time_slot, assignment_id),
            ):
                flash("This volunteer already has another active assignment for that date and time slot.", "danger")
            elif not location or location["status"] == "closed":
                flash("Choose a location that is not closed.", "danger")
            else:
                try:
                    execute(
                        """UPDATE VOLUNTEER_ASSIGNMENT
                           SET volunteer_id=%s, location_id=%s, assignment_date=%s, time_slot=%s
                           WHERE assignment_id=%s AND status='active'""",
                        (volunteer_id, location_id, parsed_date, time_slot, assignment_id),
                    )
                    flash("Volunteer assignment updated.", "success")
                    return redirect(url_for("assignments"))
                except mysql.connector.IntegrityError:
                    flash("That location already has an active volunteer for the selected date and time slot.", "danger")

    return render_template("assignment_form.html", assignment=assignment, volunteers=volunteers,
                           locations=locations, time_slots=TIME_SLOTS, page_title="Edit volunteer assignment")


@app.post("/assignments/<int:assignment_id>/complete")
@admin_required
def assignment_complete(assignment_id):
    pending_pickups = query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE assignment_id=%s AND status='scheduled'", (assignment_id,))["total"]
    if pending_pickups:
        flash("This assignment has a scheduled pickup. Record or cancel that pickup before completing the assignment.", "warning")
        return redirect(url_for("assignments"))
    _last_id, affected = execute(
        "UPDATE VOLUNTEER_ASSIGNMENT SET status='completed' WHERE assignment_id=%s AND status='active'",
        (assignment_id,),
    )
    if affected:
        flash("Assignment marked as completed. Its history has been retained.", "success")
    else:
        flash("Only active assignments can be marked completed.", "warning")
    return redirect(url_for("assignments"))


@app.post("/assignments/<int:assignment_id>/cancel")
@admin_required
def assignment_cancel(assignment_id):
    pending_pickups = query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE assignment_id=%s AND status='scheduled'", (assignment_id,))["total"]
    if pending_pickups:
        flash("This assignment has a scheduled pickup. Cancel or reschedule that pickup first.", "warning")
        return redirect(url_for("assignments"))
    _last_id, affected = execute(
        "UPDATE VOLUNTEER_ASSIGNMENT SET status='cancelled' WHERE assignment_id=%s AND status='active'",
        (assignment_id,),
    )
    if affected:
        flash("Assignment cancelled. The history has been retained.", "success")
    else:
        flash("That assignment is no longer active.", "warning")
    return redirect(url_for("assignments"))


# ---------------------------------------------------------------------------
# Shared pickup data query
#
# The separate Feature 3 and Feature 8 pages read the same PICKUP row. Their
# actions are kept in separate route sections below.
# ---------------------------------------------------------------------------


PICKUP_DETAILS_SQL = """SELECT p.pickup_id,p.scheduled_at,p.arrived_at,p.completed_at,
                              p.collected_quantity,p.status,p.allocation_id,p.assignment_id,
                              p.driver_name,p.driver_contact,
                              l.location_name,l.full_address,l.latitude,l.longitude,
                              fl.food_name,fl.unit,donor.name AS donor_name,
                              recipient.name AS recipient_name,v.name AS volunteer_name
                       FROM PICKUP p
                       JOIN LOCATION l ON l.location_id=p.location_id
                       JOIN ALLOCATION a ON a.allocation_id=p.allocation_id
                       JOIN DONATION_REQUEST dr ON dr.request_id=a.request_id
                       JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
                       JOIN ORGANIZATION donor ON donor.organization_id=fl.organization_id
                       LEFT JOIN ORGANIZATION recipient ON recipient.organization_id=dr.recipient_organization_id
                       LEFT JOIN VOLUNTEER_ASSIGNMENT va ON va.assignment_id=p.assignment_id
                       LEFT JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id"""


# ---------------------------------------------------------------------------
# Feature 3: Pickup Scheduling & Coordination
# ---------------------------------------------------------------------------


def scheduled_pickups_for_current_user():
    """Return only scheduled pickups visible to the signed-in user."""
    role = session.get("role")
    sql = PICKUP_DETAILS_SQL + " WHERE p.status='scheduled'"
    params = []

    if role == "donor":
        sql += " AND fl.organization_id=%s"
        params.append(session.get("organization_id"))
    elif role == "recipient":
        sql += " AND dr.recipient_organization_id=%s"
        params.append(session.get("organization_id"))
    elif role != "admin":
        abort(403)

    sql += " ORDER BY p.scheduled_at ASC,p.pickup_id ASC"
    return query_all(sql, tuple(params))


@app.route("/pickup-scheduling")
@login_required
def pickup_scheduling():
    """Feature 3: plan and manage pickups before collection begins."""
    return render_template(
        "pickup_scheduling.html",
        pickups=scheduled_pickups_for_current_user(),
    )


# ---------------------------------------------------------------------------
# Feature 8: Collection Execution & Outcome Tracking
# ---------------------------------------------------------------------------


@app.route("/collection-tracking")
@admin_required
def collection_tracking():
    """Feature 8: handle pickups that have already been scheduled."""
    pickups = query_all(
        PICKUP_DETAILS_SQL + " WHERE p.status='scheduled' ORDER BY p.scheduled_at ASC,p.pickup_id ASC"
    )
    return render_template("collection_tracking.html", pickups=pickups)


@app.route("/pickups")
@login_required
def pickups():
    """Backward-compatible URL; pickup scheduling is the default pickup page."""
    return redirect(url_for("pickup_scheduling"))


def pickup_form_options():
    allocations = available_allocations()
    locations = query_all(
        "SELECT location_id,location_name,area FROM LOCATION WHERE status<>'closed' ORDER BY location_name"
    )
    assignments = query_all(
        """SELECT va.assignment_id,va.location_id,va.assignment_date,va.time_slot,
                  v.name AS volunteer_name,l.location_name
           FROM VOLUNTEER_ASSIGNMENT va
           JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
           JOIN LOCATION l ON l.location_id=va.location_id
           WHERE va.status='active' AND va.assignment_date>=CURDATE()
             AND v.volunteer_status='approved'
           ORDER BY va.assignment_date,va.time_slot"""
    )
    return allocations, locations, assignments


@app.route("/pickups/new", methods=["GET", "POST"])
@admin_required
def pickup_new():
    """Feature 3: create a pickup schedule for an approved allocation."""
    allocations, locations, assignments_list = pickup_form_options()
    if request.method == "POST":
        allocation_id = request.form.get("allocation_id", type=int)
        location_id = request.form.get("location_id", type=int)
        assignment_id = request.form.get("assignment_id", type=int) or None
        driver_name = request.form.get("driver_name", "").strip()
        driver_contact = request.form.get("driver_contact", "").strip()
        scheduled_at = parse_scheduled_datetime(request.form.get("scheduled_at", ""))
        has_volunteer = bool(assignment_id)
        has_driver = bool(driver_name)

        if not allocation_id or not location_id or not scheduled_at:
            flash("Choose an allocation and location, and enter a future collection date and time.", "danger")
        elif has_volunteer == has_driver:
            flash("Choose exactly one pickup person: an assigned volunteer OR a driver name.", "danger")
        elif len(driver_name) > 120 or len(driver_contact) > 30:
            flash("Driver name or contact information is too long.", "danger")
        else:
            connection = get_db()
            cursor = connection.cursor(dictionary=True)
            try:
                connection.start_transaction()
                cursor.execute(
                    """SELECT a.allocation_id,a.allocated_quantity,dr.status
                       FROM ALLOCATION a
                       JOIN DONATION_REQUEST dr ON dr.request_id=a.request_id
                       WHERE a.allocation_id=%s FOR UPDATE""",
                    (allocation_id,),
                )
                allocation = cursor.fetchone()
                cursor.execute(
                    "SELECT location_id,status FROM LOCATION WHERE location_id=%s",
                    (location_id,),
                )
                location = cursor.fetchone()
                cursor.execute(
                    "SELECT COUNT(*) AS total FROM PICKUP WHERE allocation_id=%s AND status='scheduled'",
                    (allocation_id,),
                )
                scheduled_count = cursor.fetchone()["total"]
                cursor.execute(
                    """SELECT COALESCE(SUM(collected_quantity),0) AS total
                       FROM PICKUP WHERE allocation_id=%s AND status='successful'""",
                    (allocation_id,),
                )
                collected = Decimal(str(cursor.fetchone()["total"]))

                if not allocation or allocation["status"] != "approved":
                    raise ValueError("Choose an allocation linked to an approved donation request.")
                if not location or location["status"] == "closed":
                    raise ValueError("Choose a location that is not closed.")
                if scheduled_count:
                    raise ValueError("This allocation already has a scheduled pickup. Complete or cancel it first.")
                if Decimal(str(allocation["allocated_quantity"])) <= collected:
                    raise ValueError("There is no uncollected quantity remaining for this allocation.")

                if assignment_id:
                    cursor.execute(
                        """SELECT va.assignment_id,va.time_slot
                           FROM VOLUNTEER_ASSIGNMENT va
                           JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                           WHERE va.assignment_id=%s AND va.location_id=%s
                             AND va.assignment_date=%s AND va.status='active'
                             AND v.volunteer_status='approved'""",
                        (assignment_id, location_id, scheduled_at.date()),
                    )
                    assignment_row = cursor.fetchone()
                    if not assignment_row:
                        raise ValueError(
                            "The volunteer assignment must be active, approved, at the same location and on the pickup date."
                        )
                    if not pickup_time_matches_slot(scheduled_at, assignment_row["time_slot"]):
                        raise ValueError("The pickup time must fall inside the volunteer's assigned time slot.")

                cursor.execute(
                    """INSERT INTO PICKUP
                       (allocation_id,location_id,assignment_id,driver_name,driver_contact,
                        scheduled_at,status,collected_quantity)
                       VALUES (%s,%s,%s,%s,%s,%s,'scheduled',0)""",
                    (
                        allocation_id,
                        location_id,
                        assignment_id,
                        driver_name or None,
                        (driver_contact or None) if driver_name else None,
                        scheduled_at,
                    ),
                )
                connection.commit()
                flash("Pickup scheduled successfully.", "success")
                return redirect(url_for("pickup_scheduling"))
            except ValueError as error:
                connection.rollback()
                flash(str(error), "danger")
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()

    return render_template(
        "pickup_form.html",
        pickup=None,
        allocations=allocations,
        locations=locations,
        assignments=assignments_list,
        page_title="Schedule a pickup",
    )


@app.route("/pickups/<int:pickup_id>/edit", methods=["GET", "POST"])
@admin_required
def pickup_edit(pickup_id):
    """Feature 3: edit a schedule only while collection has not been finalized."""
    pickup = query_one("SELECT * FROM PICKUP WHERE pickup_id=%s", (pickup_id,))
    if not pickup:
        abort(404)
    if pickup["status"] != "scheduled":
        flash("Only scheduled pickups can be rescheduled.", "warning")
        return redirect(url_for("pickup_scheduling"))

    _allocations, locations, assignments_list = pickup_form_options()
    if request.method == "POST":
        location_id = request.form.get("location_id", type=int)
        assignment_id = request.form.get("assignment_id", type=int) or None
        driver_name = request.form.get("driver_name", "").strip()
        driver_contact = request.form.get("driver_contact", "").strip()
        scheduled_at = parse_scheduled_datetime(request.form.get("scheduled_at", ""))
        location = (
            query_one("SELECT location_id,status FROM LOCATION WHERE location_id=%s", (location_id,))
            if location_id else None
        )
        assignment_row = None

        if assignment_id and location and scheduled_at:
            assignment_row = query_one(
                """SELECT va.assignment_id,va.time_slot
                   FROM VOLUNTEER_ASSIGNMENT va
                   JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                   WHERE va.assignment_id=%s AND va.location_id=%s
                     AND va.assignment_date=%s AND va.status='active'
                     AND v.volunteer_status='approved'""",
                (assignment_id, location_id, scheduled_at.date()),
            )

        if not location or location["status"] == "closed" or not scheduled_at:
            flash("Choose an open location and a future date and time.", "danger")
        elif bool(assignment_id) == bool(driver_name):
            flash("Choose exactly one pickup person: an assigned volunteer OR a driver name.", "danger")
        elif assignment_id and not assignment_row:
            flash("The selected volunteer assignment must be active and match the pickup location and date.", "danger")
        elif assignment_id and not pickup_time_matches_slot(scheduled_at, assignment_row["time_slot"]):
            flash("The pickup time must fall inside the volunteer's assigned time slot.", "danger")
        elif len(driver_name) > 120 or len(driver_contact) > 30:
            flash("Driver name or contact information is too long.", "danger")
        else:
            execute(
                """UPDATE PICKUP
                   SET location_id=%s,assignment_id=%s,driver_name=%s,
                       driver_contact=%s,scheduled_at=%s
                   WHERE pickup_id=%s AND status='scheduled'""",
                (
                    location_id,
                    assignment_id,
                    driver_name or None,
                    (driver_contact or None) if driver_name else None,
                    scheduled_at,
                    pickup_id,
                ),
            )
            flash("Pickup schedule updated.", "success")
            return redirect(url_for("pickup_scheduling"))

    return render_template(
        "pickup_form.html",
        pickup=pickup,
        allocations=[],
        locations=locations,
        assignments=assignments_list,
        page_title="Reschedule pickup",
    )


# ---------------------------------------------------------------------------
# Feature 8: arrival recording and collection outcome
# ---------------------------------------------------------------------------


@app.post("/pickups/<int:pickup_id>/arrived")
@admin_required
def pickup_arrived(pickup_id):
    """Feature 8: record the assigned volunteer's or driver's arrival."""
    _last_id, affected = execute(
        """UPDATE PICKUP SET arrived_at=NOW()
           WHERE pickup_id=%s AND status='scheduled' AND arrived_at IS NULL""",
        (pickup_id,),
    )
    flash(
        "Arrival time recorded." if affected
        else "Arrival was already recorded or this pickup is no longer awaiting collection.",
        "success" if affected else "warning",
    )
    return redirect(url_for("collection_tracking"))


@app.route("/pickups/<int:pickup_id>/outcome", methods=["GET", "POST"])
@admin_required
def pickup_outcome(pickup_id):
    """Feature 8: validate and finalize the result of a scheduled collection."""
    pickup = query_one(
        """SELECT p.*,a.allocated_quantity,fl.food_name,fl.unit,l.location_name,
                  v.name AS volunteer_name
           FROM PICKUP p
           JOIN ALLOCATION a ON a.allocation_id=p.allocation_id
           JOIN DONATION_REQUEST dr ON dr.request_id=a.request_id
           JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
           JOIN LOCATION l ON l.location_id=p.location_id
           LEFT JOIN VOLUNTEER_ASSIGNMENT va ON va.assignment_id=p.assignment_id
           LEFT JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
           WHERE p.pickup_id=%s""",
        (pickup_id,),
    )
    if not pickup:
        abort(404)
    if pickup["status"] != "scheduled":
        flash("Only pickups awaiting collection can receive an outcome.", "warning")
        return redirect(url_for("collection_tracking"))

    if request.method == "POST":
        outcome = request.form.get("outcome", "")
        try:
            collected_quantity = Decimal(request.form.get("collected_quantity", "0").strip())
        except InvalidOperation:
            collected_quantity = Decimal("-1")

        if outcome not in {"successful", "unsuccessful"}:
            flash("Choose successful or unsuccessful collection.", "danger")
        elif (
            not collected_quantity.is_finite()
            or collected_quantity < 0
            or collected_quantity.as_tuple().exponent < -2
        ):
            flash("Enter a valid quantity with no more than two decimal places.", "danger")
        elif outcome == "successful" and collected_quantity <= 0:
            flash("A successful collection must have a quantity greater than zero.", "danger")
        elif outcome == "unsuccessful" and collected_quantity != 0:
            flash("An unsuccessful collection must have a collected quantity of zero.", "danger")
        else:
            connection = get_db()
            cursor = connection.cursor(dictionary=True)
            try:
                connection.start_transaction()
                cursor.execute(
                    """SELECT a.allocated_quantity,p.allocation_id
                       FROM ALLOCATION a
                       JOIN PICKUP p ON p.allocation_id=a.allocation_id
                       WHERE p.pickup_id=%s FOR UPDATE""",
                    (pickup_id,),
                )
                locked = cursor.fetchone()
                if not locked:
                    raise ValueError("Pickup or allocation was not found.")

                cursor.execute(
                    """SELECT COALESCE(SUM(collected_quantity),0) AS total
                       FROM PICKUP
                       WHERE allocation_id=%s AND status='successful' AND pickup_id<>%s""",
                    (locked["allocation_id"], pickup_id),
                )
                already_collected = Decimal(str(cursor.fetchone()["total"]))
                remaining = Decimal(str(locked["allocated_quantity"])) - already_collected

                if outcome == "successful" and collected_quantity > remaining:
                    raise ValueError(
                        f"Only {remaining} {pickup['unit']} remain in this allocation."
                    )

                cursor.execute(
                    """UPDATE PICKUP
                       SET status=%s,collected_quantity=%s,completed_at=NOW()
                       WHERE pickup_id=%s AND status='scheduled'""",
                    (outcome, collected_quantity, pickup_id),
                )
                connection.commit()
                flash("Collection outcome recorded.", "success")
                return redirect(url_for("collection_tracking"))
            except ValueError as error:
                connection.rollback()
                flash(str(error), "danger")
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()

    return render_template("pickup_outcome.html", pickup=pickup)


# ---------------------------------------------------------------------------
# Feature 3: cancel a planned pickup
# ---------------------------------------------------------------------------


@app.post("/pickups/<int:pickup_id>/cancel")
@admin_required
def pickup_cancel(pickup_id):
    """Feature 3: cancel a planned pickup before collection is finalized."""
    _last_id, affected = execute(
        "UPDATE PICKUP SET status='cancelled' WHERE pickup_id=%s AND status='scheduled'",
        (pickup_id,),
    )
    flash(
        "Pickup cancelled. The record has been retained."
        if affected else "Only scheduled pickups can be cancelled.",
        "success" if affected else "warning",
    )
    return redirect(url_for("pickup_scheduling"))


# ---------------------------------------------------------------------------
# Remaining FoodBridge features: recipients, food listings, requests,
# locations and money pledges. Feature 9 history is handled after these routes.
# ---------------------------------------------------------------------------


def get_recipient_organization(organization_id):
    return query_one(
        """SELECT organization_id,name,organization_type,email,phone,address,contact_person,
                  verification_status,account_status,created_at
           FROM ORGANIZATION WHERE organization_id=%s AND organization_type IN ('charity','shelter','recipient_other')""",
        (organization_id,),
    )


@app.route("/register/recipient", methods=["GET", "POST"])
def register_recipient():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name=request.form.get("name", "").strip()
        org_type=request.form.get("organization_type", "").strip().lower()
        email=request.form.get("email", "").strip().lower()
        phone=request.form.get("phone", "").strip()
        address=request.form.get("address", "").strip()
        contact=request.form.get("contact_person", "").strip()
        password=request.form.get("password", "")
        if not name or not contact or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter an organization name, contact person and valid email address.", "danger")
        elif org_type not in {"charity", "shelter", "recipient_other"}:
            flash("Choose charity or shelter as the organization type.", "danger")
        elif len(password)<8 or password != request.form.get("confirm_password", ""):
            flash("Password must contain at least 8 characters and both passwords must match.", "danger")
        elif query_one("SELECT organization_id FROM ORGANIZATION WHERE email=%s UNION SELECT user_id FROM `USER` WHERE email=%s LIMIT 1", (email,email)):
            flash("That email address is already registered.", "danger")
        else:
            connection=get_db(); cursor=connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute(
                    """INSERT INTO ORGANIZATION(name,organization_type,email,phone,address,contact_person,verification_status,account_status)
                       VALUES(%s,%s,%s,%s,%s,%s,'pending','active')""",
                    (name,org_type,email,phone,address,contact),
                )
                org_id=cursor.lastrowid
                cursor.execute(
                    """INSERT INTO `USER`(organization_id,name,email,password_hash,role,status)
                       VALUES(%s,%s,%s,%s,'recipient','active')""",
                    (org_id,contact,email,generate_password_hash(password)),
                )
                connection.commit()
                flash("Recipient registration submitted. An administrator must approve the organization.", "success")
                return redirect(url_for("login"))
            except mysql.connector.IntegrityError:
                connection.rollback(); flash("That email address is already in use.", "danger")
            except Exception:
                connection.rollback(); app.logger.exception("Recipient registration failed")
                flash("Registration could not be completed. Please try again.", "danger")
            finally:
                cursor.close()
    return render_template("recipient_form.html", recipient=None, public_form=True, page_title="Register as a recipient")


@app.route("/recipients")
@admin_required
def recipients():
    rows=query_all(
        """SELECT organization_id,name,organization_type,email,phone,contact_person,verification_status,account_status
           FROM ORGANIZATION WHERE organization_type IN ('charity','shelter','recipient_other') ORDER BY created_at DESC"""
    )
    return render_template("recipients.html", recipients=rows)


@app.route("/recipients/<int:organization_id>/edit", methods=["GET", "POST"])
@admin_required
def recipient_edit(organization_id):
    recipient=get_recipient_organization(organization_id)
    if not recipient: abort(404)
    if request.method=="POST":
        name=request.form.get("name", "").strip(); org_type=request.form.get("organization_type", "").strip()
        email=request.form.get("email", "").strip().lower(); phone=request.form.get("phone", "").strip()
        address=request.form.get("address", "").strip(); contact=request.form.get("contact_person", "").strip()
        verification=request.form.get("verification_status", "pending"); account=request.form.get("account_status", "active")
        if not name or not contact or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or org_type not in {"charity","shelter","recipient_other"} or verification not in {"pending","approved","rejected"} or account not in {"active","inactive"}:
            flash("Check the organization name, type, email and status values.", "danger")
        elif query_one("SELECT organization_id FROM ORGANIZATION WHERE email=%s AND organization_id<>%s UNION SELECT user_id FROM `USER` WHERE email=%s AND (organization_id IS NULL OR organization_id<>%s) LIMIT 1", (email,organization_id,email,organization_id)):
            flash("That email address is already used by another account.", "danger")
        else:
            connection=get_db(); cursor=connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute("""UPDATE ORGANIZATION SET name=%s,organization_type=%s,email=%s,phone=%s,address=%s,contact_person=%s,verification_status=%s,account_status=%s WHERE organization_id=%s""", (name,org_type,email,phone,address,contact,verification,account,organization_id))
                cursor.execute("UPDATE `USER` SET name=%s,email=%s,status=%s WHERE organization_id=%s AND role='recipient'", (contact,email,account,organization_id))
                connection.commit(); flash("Recipient profile updated.", "success")
                return redirect(url_for("recipients"))
            except Exception:
                connection.rollback(); raise
            finally: cursor.close()
    return render_template("recipient_form.html", recipient=recipient, public_form=False, page_title="Edit recipient profile")


@app.route("/my-recipient-profile", methods=["GET", "POST"])
@recipient_required
def my_recipient_profile():
    recipient=get_recipient_organization(session.get("organization_id"))
    if not recipient: abort(404)
    if request.method=="POST":
        name=request.form.get("name", "").strip(); email=request.form.get("email", "").strip().lower()
        phone=request.form.get("phone", "").strip(); address=request.form.get("address", "").strip()
        contact=request.form.get("contact_person", "").strip()
        org_id=session.get("organization_id")
        if not name or not contact or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid organization name, contact person and email.", "danger")
        elif query_one("SELECT organization_id FROM ORGANIZATION WHERE email=%s AND organization_id<>%s UNION SELECT user_id FROM `USER` WHERE email=%s AND (organization_id IS NULL OR organization_id<>%s) LIMIT 1", (email,org_id,email,org_id)):
            flash("That email address is already used by another account.", "danger")
        else:
            connection=get_db(); cursor=connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute("UPDATE ORGANIZATION SET name=%s,email=%s,phone=%s,address=%s,contact_person=%s WHERE organization_id=%s", (name,email,phone,address,contact,org_id))
                cursor.execute("UPDATE `USER` SET name=%s,email=%s WHERE user_id=%s", (contact,email,session["user_id"]))
                connection.commit(); session["user_name"]=contact
                flash("Recipient profile updated.", "success")
                return redirect(url_for("my_recipient_profile"))
            except Exception:
                connection.rollback(); raise
            finally: cursor.close()
    return render_template("my_recipient_profile.html", recipient=recipient)


@app.route("/food", methods=["GET", "POST"])
@login_required
def food_listings():
    role=session.get("role")
    if role=="donor" and request.method=="POST":
        org=query_one("SELECT verification_status FROM ORGANIZATION WHERE organization_id=%s", (session.get("organization_id"),))
        if not org or org["verification_status"]!="approved":
            flash("Your donor organization must be approved before publishing food.", "warning")
            return redirect(url_for("food_listings"))
        food_name=request.form.get("food_name", "").strip(); category=request.form.get("category", "").strip()
        description=request.form.get("description", "").strip(); unit=request.form.get("unit", "").strip()
        quantity=form_decimal(request.form, "quantity")
        prepared_raw=request.form.get("prepared_at", "").strip(); expiry_raw=request.form.get("expiry_at", "").strip()
        try: prepared_at=datetime.fromisoformat(prepared_raw); expiry_at=datetime.fromisoformat(expiry_raw)
        except ValueError: prepared_at=expiry_at=None
        if not food_name or not category or not unit or quantity is None or quantity<=0 or not prepared_at or not expiry_at or prepared_at>datetime.now() or expiry_at<=prepared_at or expiry_at<=datetime.now():
            flash("Enter food name, category, positive quantity, unit, preparation time and a later expiry time.", "danger")
        else:
            execute("INSERT IGNORE INTO FOOD_CATEGORY(category_name) VALUES(%s)", (category,))
            cat=query_one("SELECT category_id FROM FOOD_CATEGORY WHERE category_name=%s", (category,))
            execute(
                """INSERT INTO FOOD_LISTING(organization_id,category_id,food_name,description,quantity_total,quantity_available,unit,prepared_at,expiry_at,status)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'available')""",
                (session.get("organization_id"),cat["category_id"],food_name,description,quantity,quantity,unit,prepared_at,expiry_at),
            )
            flash("Surplus food listing published.", "success")
            return redirect(url_for("food_listings"))
    if role=="donor":
        rows=query_all("""SELECT fl.*,fc.category_name FROM FOOD_LISTING fl JOIN FOOD_CATEGORY fc ON fc.category_id=fl.category_id WHERE fl.organization_id=%s ORDER BY fl.created_at DESC""", (session.get("organization_id"),))
    elif role in {"recipient","admin"}:
        rows=query_all("""SELECT fl.*,fc.category_name,o.name AS donor_name FROM FOOD_LISTING fl JOIN FOOD_CATEGORY fc ON fc.category_id=fl.category_id JOIN ORGANIZATION o ON o.organization_id=fl.organization_id WHERE fl.status='available' AND fl.quantity_available>0 AND (fl.expiry_at IS NULL OR fl.expiry_at>NOW()) ORDER BY fl.expiry_at,fl.created_at DESC""")
    else: abort(403)
    categories=query_all("SELECT category_name FROM FOOD_CATEGORY ORDER BY category_name")
    return render_template("food_listings.html", listings=rows, categories=categories)


@app.route("/food/<int:listing_id>/edit", methods=["GET", "POST"])
@donor_required
def food_edit(listing_id):
    listing=query_one("""SELECT fl.*,fc.category_name FROM FOOD_LISTING fl JOIN FOOD_CATEGORY fc ON fc.category_id=fl.category_id WHERE fl.listing_id=%s AND fl.organization_id=%s""", (listing_id,session.get("organization_id")))
    if not listing: abort(404)
    if request.method=="POST":
        name=request.form.get("food_name", "").strip(); category=request.form.get("category", "").strip()
        description=request.form.get("description", "").strip(); unit=request.form.get("unit", "").strip()
        quantity=form_decimal(request.form, "quantity")
        try: prepared=datetime.fromisoformat(request.form.get("prepared_at", "")); expiry=datetime.fromisoformat(request.form.get("expiry_at", ""))
        except ValueError: prepared=expiry=None
        allocated=Decimal(str(listing["quantity_total"]))-Decimal(str(listing["quantity_available"]))
        if not name or not category or not unit or quantity is None or quantity<=0 or not prepared or not expiry or prepared>datetime.now() or expiry<=prepared or expiry<=datetime.now():
            flash("Check the food details, quantity and preparation/expiry times.", "danger")
        elif quantity<allocated:
            flash(f"Total quantity cannot be less than {allocated} already allocated.", "danger")
        else:
            execute("INSERT IGNORE INTO FOOD_CATEGORY(category_name) VALUES(%s)", (category,))
            cat=query_one("SELECT category_id FROM FOOD_CATEGORY WHERE category_name=%s", (category,))
            new_available = quantity - allocated
            execute("""UPDATE FOOD_LISTING SET category_id=%s,food_name=%s,description=%s,quantity_total=%s,quantity_available=%s,unit=%s,prepared_at=%s,expiry_at=%s,
                      status=CASE WHEN status='inactive' THEN 'inactive' WHEN %s>0 THEN 'available' ELSE 'reserved' END
                      WHERE listing_id=%s AND organization_id=%s""",
                    (cat["category_id"],name,description,quantity,new_available,unit,prepared,expiry,new_available,listing_id,session.get("organization_id")))
            flash("Food listing updated.", "success")
            return redirect(url_for("food_listings"))
    categories=query_all("SELECT category_name FROM FOOD_CATEGORY ORDER BY category_name")
    return render_template("food_edit.html", listing=listing, categories=categories)


@app.post("/food/<int:listing_id>/remove")
@donor_required
def food_remove(listing_id):
    _last_id,affected=execute("UPDATE FOOD_LISTING SET status='inactive',quantity_available=0 WHERE listing_id=%s AND organization_id=%s AND status<>'inactive'", (listing_id,session.get("organization_id")))
    flash("Food listing removed from availability. Its history is retained." if affected else "Listing was already removed or not found.", "success" if affected else "warning")
    return redirect(url_for("food_listings"))


@app.post("/food/<int:listing_id>/request")
@recipient_required
def food_request(listing_id):
    org=query_one("SELECT verification_status FROM ORGANIZATION WHERE organization_id=%s", (session.get("organization_id"),))
    qty=form_decimal(request.form, "quantity")
    if not org or org["verification_status"]!="approved":
        flash("Your recipient organization must be approved before requesting food.", "warning")
    elif qty is None or qty<=0:
        flash("Enter a quantity greater than zero.", "danger")
    else:
        connection=get_db(); cursor=connection.cursor(dictionary=True)
        try:
            connection.start_transaction()
            cursor.execute("SELECT listing_id,quantity_available,status,expiry_at FROM FOOD_LISTING WHERE listing_id=%s FOR UPDATE", (listing_id,))
            listing=cursor.fetchone()
            cursor.execute("SELECT request_id FROM DONATION_REQUEST WHERE listing_id=%s AND recipient_organization_id=%s AND status IN ('pending','approved') LIMIT 1", (listing_id,session.get("organization_id")))
            duplicate=cursor.fetchone()
            if not listing or listing["status"]!="available" or (listing["expiry_at"] and listing["expiry_at"]<=datetime.now()):
                raise ValueError("This food listing is no longer available.")
            if qty>Decimal(str(listing["quantity_available"])):
                raise ValueError("Requested quantity is greater than the available quantity.")
            if duplicate:
                raise ValueError("You already have a pending or approved request for this listing.")
            cursor.execute("INSERT INTO DONATION_REQUEST(listing_id,recipient_organization_id,requested_quantity,status) VALUES(%s,%s,%s,'pending')", (listing_id,session.get("organization_id"),qty))
            connection.commit(); flash("Food request submitted for donor/administrator review.", "success")
        except ValueError as error:
            connection.rollback(); flash(str(error), "danger")
        except Exception:
            connection.rollback(); raise
        finally: cursor.close()
    return redirect(url_for("food_listings"))


@app.route("/requests")
@login_required
def donation_requests():
    role=session.get("role")
    sql="""SELECT dr.request_id,dr.requested_quantity,dr.status,dr.submitted_at,dr.reviewed_at,
                    fl.food_name,fl.unit,donor.name AS donor_name,recipient.name AS recipient_name,
                    fl.organization_id AS donor_organization_id
             FROM DONATION_REQUEST dr JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
             JOIN ORGANIZATION donor ON donor.organization_id=fl.organization_id
             LEFT JOIN ORGANIZATION recipient ON recipient.organization_id=dr.recipient_organization_id"""
    params=[]
    if role=="recipient":
        sql+=" WHERE dr.recipient_organization_id=%s"; params.append(session.get("organization_id"))
    elif role=="donor":
        sql+=" WHERE fl.organization_id=%s"; params.append(session.get("organization_id"))
    elif role!="admin": abort(403)
    sql+=" ORDER BY dr.submitted_at DESC"
    rows=query_all(sql,tuple(params))
    return render_template("donation_requests.html", requests=rows)


@app.post("/requests/<int:request_id>/review")
@login_required
def review_donation_request(request_id):
    role=session.get("role"); decision=request.form.get("decision", "")
    if role not in {"admin","donor"}: abort(403)
    if decision not in {"approved","rejected"}: abort(400)
    connection=get_db(); cursor=connection.cursor(dictionary=True)
    try:
        connection.start_transaction()
        cursor.execute("""SELECT dr.request_id,dr.listing_id,dr.requested_quantity,dr.status,fl.organization_id,fl.quantity_available,fl.expiry_at
                          FROM DONATION_REQUEST dr JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
                          WHERE dr.request_id=%s FOR UPDATE""", (request_id,))
        row=cursor.fetchone()
        if not row: raise ValueError("Donation request was not found.")
        if role=="donor" and row["organization_id"]!=session.get("organization_id"):
            abort(403)
        if row["status"]!="pending": raise ValueError("Only pending requests can be reviewed.")
        if decision=="approved":
            if row["expiry_at"] and row["expiry_at"]<=datetime.now():
                raise ValueError("This food listing has expired and cannot be allocated.")
            if Decimal(str(row["requested_quantity"]))>Decimal(str(row["quantity_available"])):
                raise ValueError("Not enough food remains to approve this request.")
            cursor.execute("SELECT allocation_id FROM ALLOCATION WHERE request_id=%s", (request_id,))
            if cursor.fetchone(): raise ValueError("This request already has an allocation.")
            cursor.execute("INSERT INTO ALLOCATION(request_id,allocated_quantity) VALUES(%s,%s)", (request_id,row["requested_quantity"]))
            cursor.execute("UPDATE FOOD_LISTING SET status=IF(quantity_available<=%s,'reserved','available'),quantity_available=quantity_available-%s WHERE listing_id=%s", (row["requested_quantity"],row["requested_quantity"],row["listing_id"]))
        cursor.execute("UPDATE DONATION_REQUEST SET status=%s,reviewed_at=NOW() WHERE request_id=%s AND status='pending'", (decision,request_id))
        connection.commit()
        flash("Request approved and food allocated." if decision=="approved" else "Request rejected.", "success")
    except ValueError as error:
        connection.rollback(); flash(str(error), "danger")
    except Exception:
        connection.rollback(); raise
    finally: cursor.close()
    return redirect(url_for("donation_requests"))


@app.route("/locations", methods=["GET", "POST"])
@admin_required
def locations():
    if request.method=="POST":
        name=request.form.get("location_name", "").strip(); address=request.form.get("full_address", "").strip()
        area=request.form.get("area", "").strip(); contact=request.form.get("contact_info", "").strip()
        hours=request.form.get("operating_hours", "").strip(); status=request.form.get("status", "available")
        lat=request.form.get("latitude", "").strip(); lon=request.form.get("longitude", "").strip()
        try: lat_value=Decimal(lat) if lat else None; lon_value=Decimal(lon) if lon else None
        except InvalidOperation: lat_value=lon_value=None
        if not name or not address or status not in {"available","occupied","closed"}:
            flash("Location name, full address and valid status are required.", "danger")
        elif (lat and (lat_value is None or not lat_value.is_finite() or not Decimal("-90")<=lat_value<=Decimal("90"))) or (lon and (lon_value is None or not lon_value.is_finite() or not Decimal("-180")<=lon_value<=Decimal("180"))) or bool(lat)!=bool(lon):
            flash("Enter both valid coordinates, or leave both blank.", "danger")
        else:
            execute("""INSERT INTO LOCATION(location_name,full_address,area,latitude,longitude,contact_info,operating_hours,status)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""", (name,address,area or None,lat_value,lon_value,contact or None,hours or None,status))
            flash("Collection location added.", "success")
            return redirect(url_for("locations"))
    rows=query_all("""SELECT l.*,
                       (SELECT GROUP_CONCAT(CONCAT(v.name,' (',va.assignment_date,', ',va.time_slot,')') ORDER BY va.assignment_date SEPARATOR '; ')
                        FROM VOLUNTEER_ASSIGNMENT va JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                        WHERE va.location_id=l.location_id AND va.status='active' AND va.assignment_date>=CURDATE()) AS assigned_volunteers
                    FROM LOCATION l ORDER BY l.location_name""")
    return render_template("locations.html", locations=rows)


@app.route("/locations/<int:location_id>/edit", methods=["GET", "POST"])
@admin_required
def location_edit(location_id):
    location=query_one("SELECT * FROM LOCATION WHERE location_id=%s", (location_id,))
    if not location: abort(404)
    if request.method=="POST":
        name=request.form.get("location_name", "").strip(); address=request.form.get("full_address", "").strip()
        area=request.form.get("area", "").strip(); contact=request.form.get("contact_info", "").strip()
        hours=request.form.get("operating_hours", "").strip(); status=request.form.get("status", "available")
        lat=request.form.get("latitude", "").strip(); lon=request.form.get("longitude", "").strip()
        try: lat_value=Decimal(lat) if lat else None; lon_value=Decimal(lon) if lon else None
        except InvalidOperation: lat_value=lon_value=None
        if not name or not address or status not in {"available","occupied","closed"}:
            flash("Location name, address and valid status are required.", "danger")
        elif (lat and (lat_value is None or not lat_value.is_finite() or not Decimal("-90")<=lat_value<=Decimal("90"))) or (lon and (lon_value is None or not lon_value.is_finite() or not Decimal("-180")<=lon_value<=Decimal("180"))) or bool(lat)!=bool(lon):
            flash("Enter both valid coordinates, or leave both blank.", "danger")
        elif status == "closed":
            active_assignments=query_one("SELECT COUNT(*) AS total FROM VOLUNTEER_ASSIGNMENT WHERE location_id=%s AND status='active' AND assignment_date>=CURDATE()", (location_id,))["total"]
            scheduled_pickups=query_one("SELECT COUNT(*) AS total FROM PICKUP WHERE location_id=%s AND status='scheduled'", (location_id,))["total"]
            if active_assignments or scheduled_pickups:
                flash("This location has active assignments or scheduled pickups. Cancel or reschedule them before closing the location.", "warning")
            else:
                execute("""UPDATE LOCATION SET location_name=%s,full_address=%s,area=%s,latitude=%s,longitude=%s,contact_info=%s,operating_hours=%s,status=%s WHERE location_id=%s""",
                        (name,address,area or None,lat_value,lon_value,contact or None,hours or None,status,location_id))
                flash("Location updated.", "success")
                return redirect(url_for("locations"))
        else:
            execute("""UPDATE LOCATION SET location_name=%s,full_address=%s,area=%s,latitude=%s,longitude=%s,contact_info=%s,operating_hours=%s,status=%s WHERE location_id=%s""",
                    (name,address,area or None,lat_value,lon_value,contact or None,hours or None,status,location_id))
            flash("Location updated.", "success")
            return redirect(url_for("locations"))
    return render_template("location_form.html", location=location)


@app.route("/requirements", methods=["GET", "POST"])
@login_required
def food_requirements():
    role=session.get("role")
    if role=="recipient" and request.method=="POST":
        org=query_one("SELECT verification_status FROM ORGANIZATION WHERE organization_id=%s", (session.get("organization_id"),))
        food=request.form.get("food_name", "").strip(); unit=request.form.get("unit", "").strip()
        qty=form_decimal(request.form, "quantity_needed"); unit_cost=form_decimal(request.form, "estimated_unit_cost_bdt")
        assignment_id=request.form.get("assignment_id", type=int) or None
        needed_raw=request.form.get("needed_by", "").strip()
        try: needed_by=date.fromisoformat(needed_raw) if needed_raw else None
        except ValueError: needed_by=None
        if not org or org["verification_status"]!="approved":
            flash("Your recipient organization must be approved before publishing requirements.", "warning")
        elif not food or not unit or qty is None or qty<=0 or unit_cost is None or unit_cost<=0:
            flash("Enter food name, positive quantity, unit and a valid estimated unit cost.", "danger")
        elif needed_raw and not needed_by:
            flash("Enter a valid needed-by date.", "danger")
        elif assignment_id and not query_one("""SELECT va.assignment_id FROM VOLUNTEER_ASSIGNMENT va
                                                JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                                                WHERE va.assignment_id=%s AND va.status='active'
                                                  AND va.assignment_date>=CURDATE() AND v.volunteer_status='approved'""", (assignment_id,)):
            flash("Choose an upcoming active assignment with an approved volunteer, or leave it blank.", "danger")
        else:
            execute("""INSERT INTO FOOD_REQUIREMENT(recipient_organization_id,assignment_id,food_name,quantity_needed,unit,estimated_unit_cost_bdt,needed_by,status)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,'open')""", (session.get("organization_id"),assignment_id,food,qty,unit,unit_cost,needed_by))
            flash("Food requirement published for donors.", "success")
            return redirect(url_for("food_requirements"))
    if role=="admin":
        where=""
        params=()
    elif role=="recipient":
        where="WHERE fr.recipient_organization_id=%s"; params=(session.get("organization_id"),)
    elif role=="donor":
        where="WHERE fr.status IN ('open','funded')"; params=()
    else: abort(403)
    rows=query_all(f"""SELECT fr.*,o.name AS recipient_name,va.assignment_date,va.time_slot,l.location_name,
                       COALESCE((SELECT SUM(md.pledge_amount_bdt) FROM MONEY_DONATION md WHERE md.requirement_id=fr.requirement_id AND md.pledge_status='pledged'),0) AS pledged_total,
                       COALESCE((SELECT SUM(md.pledge_amount_bdt) FROM MONEY_DONATION md WHERE md.requirement_id=fr.requirement_id AND md.donor_organization_id=%s AND md.pledge_status='pledged'),0) AS my_pledge
                    FROM FOOD_REQUIREMENT fr JOIN ORGANIZATION o ON o.organization_id=fr.recipient_organization_id
                    LEFT JOIN VOLUNTEER_ASSIGNMENT va ON va.assignment_id=fr.assignment_id
                    LEFT JOIN LOCATION l ON l.location_id=va.location_id {where}
                    ORDER BY fr.created_at DESC""", (session.get("organization_id") or 0,)+params)
    assignment_options=query_all("""SELECT va.assignment_id,va.assignment_date,va.time_slot,l.location_name,v.name AS volunteer_name
                                  FROM VOLUNTEER_ASSIGNMENT va JOIN LOCATION l ON l.location_id=va.location_id
                                  JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                                  WHERE va.status='active' AND va.assignment_date>=CURDATE() ORDER BY va.assignment_date""")
    return render_template("food_requirements.html", requirements=rows, assignment_options=assignment_options)


@app.post("/requirements/<int:requirement_id>/pledge")
@donor_required
def pledge_money(requirement_id):
    donor=query_one("SELECT verification_status FROM ORGANIZATION WHERE organization_id=%s", (session.get("organization_id"),))
    amount=form_decimal(request.form, "amount")
    if not donor or donor["verification_status"]!="approved":
        flash("Your donor organization must be approved before making a pledge.", "warning")
        return redirect(url_for("food_requirements"))
    if amount is None or amount<=0:
        flash("Enter a pledge amount greater than zero.", "danger")
        return redirect(url_for("food_requirements"))
    connection=get_db(); cursor=connection.cursor(dictionary=True)
    try:
        connection.start_transaction()
        cursor.execute("SELECT requirement_id,quantity_needed,estimated_unit_cost_bdt,status FROM FOOD_REQUIREMENT WHERE requirement_id=%s FOR UPDATE", (requirement_id,))
        req=cursor.fetchone()
        if not req or req["status"] not in {"open","funded"}:
            raise ValueError("This food requirement is not accepting pledges.")
        target=Decimal(str(req["quantity_needed"]))*Decimal(str(req["estimated_unit_cost_bdt"]))
        cursor.execute("SELECT COALESCE(SUM(pledge_amount_bdt),0) AS total FROM MONEY_DONATION WHERE requirement_id=%s AND pledge_status='pledged'", (requirement_id,))
        pledged=Decimal(str(cursor.fetchone()["total"]))
        remaining=target-pledged
        if amount>remaining:
            raise ValueError(f"Pledge is higher than the remaining target of BDT {max(remaining,Decimal('0')):.2f}.")
        cursor.execute("INSERT INTO MONEY_DONATION(requirement_id,donor_organization_id,pledge_amount_bdt,pledge_status) VALUES(%s,%s,%s,'pledged')", (requirement_id,session.get("organization_id"),amount))
        if pledged+amount>=target:
            cursor.execute("UPDATE FOOD_REQUIREMENT SET status='funded' WHERE requirement_id=%s", (requirement_id,))
        connection.commit()
        flash("Money pledge recorded. This is a pledge record, not an online payment.", "success")
    except ValueError as error:
        connection.rollback(); flash(str(error), "danger")
    except Exception:
        connection.rollback(); raise
    finally: cursor.close()
    return redirect(url_for("food_requirements"))


@app.post("/requirements/<int:requirement_id>/purchase")
@admin_required
def update_requirement_purchase(requirement_id):
    qty=form_decimal(request.form, "quantity_purchased"); spent=form_decimal(request.form, "amount_spent_bdt")
    requirement=query_one("SELECT quantity_needed,status FROM FOOD_REQUIREMENT WHERE requirement_id=%s", (requirement_id,))
    if qty is None or qty<0 or spent is None or spent<0:
        flash("Purchased quantity and amount spent must be zero or greater.", "danger")
    elif not requirement:
        flash("Food requirement was not found.", "warning")
    elif requirement["status"] == "cancelled":
        flash("A cancelled food requirement cannot be updated.", "warning")
    elif qty > Decimal(str(requirement["quantity_needed"])):
        flash("Purchased quantity cannot exceed the requested quantity. This helps prevent excess food purchases.", "danger")
    else:
        new_status = "fulfilled" if qty >= Decimal(str(requirement["quantity_needed"])) else ("purchased" if qty > 0 or spent > 0 else requirement["status"])
        _last_id,affected=execute("""UPDATE FOOD_REQUIREMENT SET quantity_purchased=%s,amount_spent_bdt=%s,status=%s
                         WHERE requirement_id=%s""", (qty,spent,new_status,requirement_id))
        flash("Purchase progress updated." if affected else "No change was made.", "success" if affected else "info")
    return redirect(url_for("food_requirements"))


# ---------------------------------------------------------------------------
# Feature 9: Donation History & Distribution Monitoring
# ---------------------------------------------------------------------------


@app.route("/history")
@login_required
def donation_history():
    """Feature 9: read completed collection records and summarize distribution."""
    role = session.get("role")

    common_from = """FROM PICKUP p
                     JOIN ALLOCATION a ON a.allocation_id=p.allocation_id
                     JOIN DONATION_REQUEST dr ON dr.request_id=a.request_id
                     JOIN FOOD_LISTING fl ON fl.listing_id=dr.listing_id
                     JOIN ORGANIZATION donor ON donor.organization_id=fl.organization_id
                     LEFT JOIN ORGANIZATION recipient ON recipient.organization_id=dr.recipient_organization_id
                     JOIN LOCATION l ON l.location_id=p.location_id"""

    completed_where = " WHERE p.status IN ('successful','unsuccessful') AND p.completed_at IS NOT NULL"
    successful_where = " WHERE p.status='successful' AND p.completed_at IS NOT NULL"
    params = []

    if role == "donor":
        organization_filter = " AND fl.organization_id=%s"
        params.append(session.get("organization_id"))
    elif role == "recipient":
        organization_filter = " AND dr.recipient_organization_id=%s"
        params.append(session.get("organization_id"))
    elif role == "admin":
        organization_filter = ""
    else:
        abort(403)

    completed_base = common_from + completed_where + organization_filter
    successful_base = common_from + successful_where + organization_filter

    # Only successful collections count as food distributed.
    total = query_one(
        "SELECT COALESCE(SUM(p.collected_quantity),0) AS total " + successful_base,
        tuple(params),
    )["total"]

    monthly = query_all(
        """SELECT DATE_FORMAT(p.completed_at,'%Y-%m') AS month_key,
                  DATE_FORMAT(p.completed_at,'%b %Y') AS month_label,
                  COALESCE(SUM(p.collected_quantity),0) AS total_food,
                  COUNT(*) AS pickup_count """
        + successful_base
        + " GROUP BY DATE_FORMAT(p.completed_at,'%Y-%m'),DATE_FORMAT(p.completed_at,'%b %Y') "
          "ORDER BY month_key",
        tuple(params),
    )

    # Keep unsuccessful attempts in the history table too, so Feature 9 reads
    # all finalized outcomes. They do not add to the distributed-food totals.
    history = query_all(
        """SELECT p.pickup_id,p.completed_at,p.collected_quantity,p.status,
                  fl.food_name,fl.unit,donor.name AS donor_name,
                  recipient.name AS recipient_name,l.location_name """
        + completed_base
        + " ORDER BY p.completed_at DESC LIMIT 100",
        tuple(params),
    )

    max_food = max([float(row["total_food"]) for row in monthly], default=0)
    return render_template(
        "donation_history.html",
        monthly=monthly,
        history=history,
        total_food=total,
        max_food=max_food,
    )


# ---------------------------------------------------------------------------
# Error pages
# ---------------------------------------------------------------------------


@app.errorhandler(400)
def bad_request(error):
    return render_template("error.html", code=400, message=getattr(error, "description", "Bad request.")), 400


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="You do not have permission to view this page."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="The page or record you requested could not be found."), 404


if __name__ == "__main__":
    # 0.0.0.0 allows a phone on the same trusted Wi-Fi network to reach this laptop.
    # Keep the Flask development server off the public internet; deploy with HTTPS for public use.
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
