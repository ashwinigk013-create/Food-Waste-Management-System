import csv
import io
import os
from datetime import date, datetime
from functools import wraps

import mysql.connector
from flask import (Flask, Response, flash, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "development-only-change-me")

DELIVERY_STATUSES = ["Pending", "Assigned", "Picked Up", "In Transit", "Delivered", "Cancelled"]
DONATION_STATUSES = ["Available", "Assigned", "Collected", "Completed", "Cancelled"]
ROLES = ["admin", "donor", "volunteer", "ngo"]
# Each role lands on its own home page; only the admin sees the global dashboard.
ROLE_HOME = {
    "admin": "dashboard",
    "donor": "donor_portal",
    "volunteer": "volunteer_portal",
    "ngo": "ngo_portal",
}


def role_home(role):
    return ROLE_HOME.get(role, "index")


# --------------------------------------------------------------------------- #
# Loyalty-points configuration
# --------------------------------------------------------------------------- #
# The database stores donated quantities, not prices. To apply the loyalty rule
# ("every Rs.10,000 of donated food earns 1 point") we estimate a rupee value
# from each item's quantity using an indicative per-category rate.
VALUE_PER_UNIT = {
    "Staples": 60.0, "Prepared": 90.0, "Bakery": 40.0,
    "Fruits": 80.0, "Dairy": 70.0, "Snacks": 50.0,
}
DEFAULT_VALUE_PER_UNIT = 60.0
VALUE_PER_POINT = 10000  # Rs.10,000 of estimated value = 1 loyalty point
# Reusable SQL fragment that estimates the value of one FOOD_ITEM row.
ITEM_VALUE_CASE = (
    "CASE i.Category "
    + " ".join(f"WHEN '{cat}' THEN {rate}" for cat, rate in VALUE_PER_UNIT.items())
    + f" ELSE {DEFAULT_VALUE_PER_UNIT} END"
)


def parse_iso_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def resolve_date_range():
    """Resolve the dashboard date filter against the real data span."""
    bounds = fetch_one("SELECT MIN(Donation_Date) AS min_date, MAX(Donation_Date) AS max_date FROM FOOD_DONATION")
    min_date = bounds["min_date"] or date.today()
    max_date = bounds["max_date"] or date.today()
    date_from = parse_iso_date(request.args.get("date_from")) or min_date
    date_to = parse_iso_date(request.args.get("date_to")) or max_date
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    return min_date, max_date, date_from, date_to


def range_donor_report(date_from, date_to):
    """Every donor who donated in the window, with value estimate and points."""
    rows = fetch_all(f"""
        SELECT dn.Donor_ID, dn.Name, dn.Donor_Type, dn.City, dn.Phone,
               COUNT(DISTINCT d.Donation_ID) AS DonationCount,
               COALESCE(SUM(i.Quantity), 0) AS TotalQuantity,
               COALESCE(SUM(i.Quantity * {ITEM_VALUE_CASE}), 0) AS EstValue
        FROM FOOD_DONATION d
        JOIN DONOR dn ON dn.Donor_ID = d.Donor_ID
        LEFT JOIN FOOD_ITEM i ON i.Donation_ID = d.Donation_ID
        WHERE d.Donation_Date BETWEEN %s AND %s
        GROUP BY dn.Donor_ID, dn.Name, dn.Donor_Type, dn.City, dn.Phone
        ORDER BY EstValue DESC, DonationCount DESC, dn.Name
    """, (date_from, date_to))
    for row in rows:
        row["EstValue"] = float(row["EstValue"] or 0)
        row["Points"] = int(row["EstValue"] // VALUE_PER_POINT)
    return rows


def range_volunteer_report(date_from, date_to):
    """Per-volunteer delivery performance for donations made in the window."""
    rows = fetch_all("""
        SELECT v.Vol_ID, v.Name, v.Vehicle_Type, v.Phone,
               COUNT(dl.Delivery_ID) AS TotalDeliveries,
               SUM(dl.Status = 'Delivered') AS Delivered,
               SUM(dl.Status IN ('Pending','Assigned','Picked Up','In Transit')) AS InProgress,
               SUM(dl.Status = 'Cancelled') AS Cancelled
        FROM VOLUNTEER v
        JOIN DELIVERY dl ON dl.Vol_ID = v.Vol_ID
        JOIN FOOD_DONATION d ON d.Donation_ID = dl.Donation_ID
        WHERE d.Donation_Date BETWEEN %s AND %s
        GROUP BY v.Vol_ID, v.Name, v.Vehicle_Type, v.Phone
        ORDER BY Delivered DESC, TotalDeliveries DESC, v.Name
    """, (date_from, date_to))
    for row in rows:
        total = row["TotalDeliveries"] or 0
        row["Delivered"] = int(row["Delivered"] or 0)
        row["InProgress"] = int(row["InProgress"] or 0)
        row["Cancelled"] = int(row["Cancelled"] or 0)
        row["Rate"] = round(row["Delivered"] / total * 100) if total else 0
    return rows


# --------------------------------------------------------------------------- #
# Database helpers
# --------------------------------------------------------------------------- #
def get_db():
    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=os.getenv("MYSQL_DATABASE", "food_waste_management"),
        autocommit=False,
    )


def fetch_all(query, params=None):
    db = get_db()
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute(query, params or ())
        return cursor.fetchall()
    finally:
        db.close()


def fetch_one(query, params=None):
    db = get_db()
    try:
        cursor = db.cursor(dictionary=True)
        cursor.execute(query, params or ())
        return cursor.fetchone()
    finally:
        db.close()


def execute(query, params=None):
    db = get_db()
    try:
        cursor = db.cursor()
        cursor.execute(query, params or ())
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def next_id(table, column):
    row = fetch_one(f"SELECT COALESCE(MAX({column}),0)+1 AS nid FROM {table}")
    return row["nid"]


# --------------------------------------------------------------------------- #
# Auth helpers
# --------------------------------------------------------------------------- #
def current_user():
    if "user_id" not in session:
        return None
    return {
        "id": session.get("user_id"),
        "username": session.get("username"),
        "role": session.get("role"),
        "ref_id": session.get("ref_id"),
    }


def login_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                flash("Please log in to continue.", "error")
                return redirect(url_for("login", next=request.path))
            if roles and user["role"] not in roles:
                flash("Your account is not authorised for that page.", "error")
                return redirect(url_for(role_home(user["role"])))
            return view(*args, **kwargs)

        return wrapper

    return decorator


@app.context_processor
def inject_globals():
    return {
        "current_user": current_user(),
        "today": date.today().isoformat(),
        "delivery_statuses": DELIVERY_STATUSES,
        "donation_statuses": DONATION_STATUSES,
    }


# --------------------------------------------------------------------------- #
# Pagination helper
# --------------------------------------------------------------------------- #
def paginate(total, per_page=10):
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    return {
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "offset": (page - 1) * per_page,
        "total": total,
    }


@app.template_filter("status_class")
def status_class(status):
    mapping = {
        "Available": "ok", "Completed": "ok", "Delivered": "ok",
        "Assigned": "info", "Picked Up": "info", "In Transit": "warn",
        "Pending": "warn", "Collected": "info", "Cancelled": "bad",
    }
    return mapping.get(status, "info")


# --------------------------------------------------------------------------- #
# Public: landing + auth
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    stats = {
        "donations": fetch_one("SELECT COUNT(*) AS value FROM FOOD_DONATION")["value"],
        "meals": fetch_one("SELECT COALESCE(SUM(Quantity),0) AS value FROM FOOD_ITEM")["value"],
        "ngos": fetch_one("SELECT COUNT(*) AS value FROM NGO")["value"],
        "volunteers": fetch_one("SELECT COUNT(*) AS value FROM VOLUNTEER")["value"],
    }
    return render_template("index.html", stats=stats)


@app.route("/login")
def login():
    """Step 1 - pick a role. Each option leads to its own sign-in page."""
    return render_template("login.html", role=None)


@app.route("/login/<role>", methods=["GET", "POST"])
def login_role(role):
    """Step 2 - sign in as the chosen role. The account must match the role."""
    if role not in ROLES:
        flash("Unknown role selected.", "error")
        return redirect(url_for("login"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        row = fetch_one("SELECT * FROM USERS WHERE Username=%s", (username,))
        if not row or not check_password_hash(row["Password_Hash"], password):
            flash("Invalid username or password.", "error")
        elif row["Role"] != role:
            flash(f"That is a '{row['Role']}' account. Please use the {row['Role'].title()} sign-in option.", "error")
        else:
            session.clear()
            session["user_id"] = row["User_ID"]
            session["username"] = row["Username"]
            session["role"] = row["Role"]
            session["ref_id"] = row["Ref_ID"]
            flash(f"Welcome back, {row['Username']}!", "success")
            nxt = request.args.get("next")
            if not (nxt and nxt.startswith("/")):
                nxt = url_for(role_home(role))
            return redirect(nxt)
    return render_template("login.html", role=role)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
@app.route("/dashboard")
@login_required("admin")
def dashboard():
    stats = {
        "donors": fetch_one("SELECT COUNT(*) AS value FROM DONOR")["value"],
        "donations": fetch_one("SELECT COUNT(*) AS value FROM FOOD_DONATION")["value"],
        "available": fetch_one("""
            SELECT COUNT(*) AS value FROM FOOD_ITEM i
            JOIN FOOD_DONATION d ON d.Donation_ID=i.Donation_ID
            WHERE d.Status='Available'
        """)["value"],
        "volunteers": fetch_one("SELECT COUNT(*) AS value FROM VOLUNTEER")["value"],
        "ngos": fetch_one("SELECT COUNT(*) AS value FROM NGO")["value"],
        "deliveries": fetch_one("SELECT COUNT(*) AS value FROM DELIVERY")["value"],
        "pending": fetch_one("""
            SELECT COUNT(*) AS value FROM DELIVERY
            WHERE Status IN ('Pending','Assigned','Picked Up','In Transit')
        """)["value"],
        "completed": fetch_one("SELECT COUNT(*) AS value FROM DELIVERY WHERE Status='Delivered'")["value"],
    }
    donation_status = fetch_all("SELECT Status, COUNT(*) AS count FROM FOOD_DONATION GROUP BY Status ORDER BY Status")
    delivery_status = fetch_all("SELECT Status, COUNT(*) AS count FROM DELIVERY GROUP BY Status ORDER BY Status")
    category_data = fetch_all("SELECT Category, COUNT(*) AS count, SUM(Quantity) AS quantity FROM FOOD_ITEM GROUP BY Category ORDER BY Category")
    monthly = fetch_all("""
        SELECT DATE_FORMAT(Donation_Date,'%Y-%m') AS Month, COUNT(*) AS count
        FROM FOOD_DONATION GROUP BY Month ORDER BY Month
    """)
    recent_donations = fetch_all("""
        SELECT d.Donation_ID, d.Donation_Date, d.Status, n.Name AS DonorName,
               COUNT(i.Item_No) AS ItemCount,
               COALESCE(SUM(i.Quantity), 0) AS TotalQuantity
        FROM FOOD_DONATION d
        JOIN DONOR n ON n.Donor_ID=d.Donor_ID
        LEFT JOIN FOOD_ITEM i ON i.Donation_ID=d.Donation_ID
        GROUP BY d.Donation_ID, d.Donation_Date, d.Status, n.Name
        ORDER BY d.Donation_Date DESC, d.Donation_ID DESC LIMIT 8
    """)
    expiring = fetch_all("""
        SELECT f.Donation_ID, f.Item_No, f.Item_Name, f.Category, f.Quantity, f.Unit,
               f.Expiry_Date, DATEDIFF(f.Expiry_Date, CURDATE()) AS Days_Left
        FROM FOOD_ITEM f
        WHERE f.Expiry_Date <= DATE_ADD(CURDATE(), INTERVAL 7 DAY)
        ORDER BY f.Expiry_Date LIMIT 10
    """)
    activity = fetch_all("""
        SELECT 'Delivery' AS Kind, d.Delivery_ID AS Ref, d.Status AS Detail,
               COALESCE(d.Pickup_Time, d.Drop_Time) AS Happened,
               CONCAT('Delivery #', d.Delivery_ID, ' to ', n.Name) AS Description
        FROM DELIVERY d JOIN NGO n ON n.NGO_ID=d.NGO_ID
        WHERE COALESCE(d.Pickup_Time, d.Drop_Time) IS NOT NULL
        ORDER BY Happened DESC LIMIT 6
    """)

    # ---- Date-range analytics (single dashboard) ----
    min_date, max_date, date_from, date_to = resolve_date_range()
    range_donors = range_donor_report(date_from, date_to)
    range_volunteers = range_volunteer_report(date_from, date_to)
    top_donor = range_donors[0] if range_donors else None
    range_summary = {
        "donors": len(range_donors),
        "donations": fetch_one(
            "SELECT COUNT(*) AS value FROM FOOD_DONATION WHERE Donation_Date BETWEEN %s AND %s",
            (date_from, date_to),
        )["value"],
        "deliveries": fetch_one(
            "SELECT COUNT(*) AS value FROM DELIVERY dl "
            "JOIN FOOD_DONATION d ON d.Donation_ID=dl.Donation_ID "
            "WHERE d.Donation_Date BETWEEN %s AND %s",
            (date_from, date_to),
        )["value"],
        "value": sum(r["EstValue"] for r in range_donors),
        "points": sum(r["Points"] for r in range_donors),
    }
    return render_template(
        "dashboard.html", stats=stats, donation_status=donation_status,
        delivery_status=delivery_status, category_data=category_data,
        monthly=monthly, recent_donations=recent_donations, expiring=expiring,
        activity=activity,
        range_donors=range_donors, range_volunteers=range_volunteers,
        top_donor=top_donor, range_summary=range_summary,
        min_date=min_date.isoformat(), max_date=max_date.isoformat(),
        range_from=date_from.isoformat(), range_to=date_to.isoformat(),
    )


@app.route("/dashboard/range-report.csv")
@login_required("admin")
def export_range_report():
    """Downloadable donor + volunteer report for the selected date range."""
    _min, _max, date_from, date_to = resolve_date_range()
    donors = range_donor_report(date_from, date_to)
    volunteers = range_volunteer_report(date_from, date_to)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([f"Donation Analytics Report: {date_from} to {date_to}"])
    writer.writerow([])
    writer.writerow(["DONORS WHO DONATED IN RANGE"])
    writer.writerow(["Donor_ID", "Donor", "Type", "City", "Phone",
                     "Donations", "Quantity", "Estimated_Value_INR", "Loyalty_Points"])
    for r in donors:
        writer.writerow([r["Donor_ID"], r["Name"], r["Donor_Type"], r["City"], r["Phone"],
                         r["DonationCount"], r["TotalQuantity"], f"{r['EstValue']:.2f}", r["Points"]])
    if donors:
        writer.writerow([])
        writer.writerow(["Highest donor", donors[0]["Name"],
                         f"{donors[0]['EstValue']:.2f}", f"{donors[0]['Points']} pts"])
    writer.writerow([])
    writer.writerow(["VOLUNTEER PERFORMANCE"])
    writer.writerow(["Vol_ID", "Volunteer", "Vehicle", "Phone", "Total_Deliveries",
                     "Delivered", "In_Progress", "Cancelled", "Completion_%"])
    for v in volunteers:
        writer.writerow([v["Vol_ID"], v["Name"], v["Vehicle_Type"], v["Phone"],
                         v["TotalDeliveries"], v["Delivered"], v["InProgress"],
                         v["Cancelled"], v["Rate"]])
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition":
                 f"attachment; filename=range_report_{date_from}_{date_to}.csv"},
    )


# --------------------------------------------------------------------------- #
# Donors
# --------------------------------------------------------------------------- #
DONOR_SORTS = {"id": "Donor_ID", "name": "Name", "city": "City", "type": "Donor_Type"}


@app.route("/donors")
@login_required("admin")
def donors():
    search = request.args.get("q", "").strip()
    sort = request.args.get("sort", "id")
    order_col = DONOR_SORTS.get(sort, "Donor_ID")
    where, params = "", ()
    if search:
        where = " WHERE Name LIKE %s OR City LIKE %s OR Donor_Type LIKE %s OR Phone LIKE %s"
        params = tuple([f"%{search}%"] * 4)
    total = fetch_one(f"SELECT COUNT(*) AS value FROM DONOR{where}", params)["value"]
    page = paginate(total, 10)
    rows = fetch_all(
        f"SELECT * FROM DONOR{where} ORDER BY {order_col} LIMIT %s OFFSET %s",
        params + (page["per_page"], page["offset"]),
    )
    return render_template("donors.html", donors=rows, search=search, sort=sort, page=page)


@app.route("/donors/add", methods=["POST"])
@login_required("admin")
def add_donor():
    try:
        execute(
            "INSERT INTO DONOR (Donor_ID,Name,Donor_Type,Phone,Street,City,Pincode) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (next_id("DONOR", "Donor_ID"), request.form["name"], request.form["donor_type"],
             request.form["phone"], request.form["street"], request.form["city"],
             request.form["pincode"]),
        )
        flash("Donor added successfully.", "success")
    except Exception as exc:
        flash(f"Could not add donor: {exc}", "error")
    return redirect(url_for("donors"))


@app.route("/donors/<int:donor_id>/edit", methods=["POST"])
@login_required("admin")
def edit_donor(donor_id):
    try:
        execute(
            "UPDATE DONOR SET Name=%s,Donor_Type=%s,Phone=%s,Street=%s,City=%s,Pincode=%s "
            "WHERE Donor_ID=%s",
            (request.form["name"], request.form["donor_type"], request.form["phone"],
             request.form["street"], request.form["city"], request.form["pincode"], donor_id),
        )
        flash("Donor updated.", "success")
    except Exception as exc:
        flash(f"Could not update donor: {exc}", "error")
    return redirect(url_for("donors"))


@app.route("/donors/<int:donor_id>/delete", methods=["POST"])
@login_required("admin")
def delete_donor(donor_id):
    try:
        execute("DELETE FROM DONOR WHERE Donor_ID=%s", (donor_id,))
        flash("Donor deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete donor (related records exist): {exc}", "error")
    return redirect(url_for("donors"))


# --------------------------------------------------------------------------- #
# Donations + items
# --------------------------------------------------------------------------- #
@app.route("/donations")
@login_required("admin")
def donations():
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    category = request.args.get("category", "").strip()
    conditions, params = [], []
    if search:
        conditions.append("(n.Name LIKE %s OR d.Status LIKE %s)")
        params += [f"%{search}%", f"%{search}%"]
    if status:
        conditions.append("d.Status=%s")
        params.append(status)
    if category:
        conditions.append("EXISTS (SELECT 1 FROM FOOD_ITEM fi WHERE fi.Donation_ID=d.Donation_ID AND fi.Category=%s)")
        params.append(category)
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    base = f"""
        FROM FOOD_DONATION d
        JOIN DONOR n ON n.Donor_ID=d.Donor_ID
        LEFT JOIN FOOD_ITEM i ON i.Donation_ID=d.Donation_ID
        {where}
    """
    total = fetch_one(f"SELECT COUNT(DISTINCT d.Donation_ID) AS value {base}", tuple(params))["value"]
    page = paginate(total, 10)
    rows = fetch_all(
        f"""
        SELECT d.Donation_ID, d.Donor_ID, d.Donation_Date, d.Status, n.Name AS DonorName,
               COUNT(i.Item_No) AS ItemCount, COALESCE(SUM(i.Quantity),0) AS TotalQuantity
        {base}
        GROUP BY d.Donation_ID, d.Donor_ID, d.Donation_Date, d.Status, n.Name
        ORDER BY d.Donation_ID DESC LIMIT %s OFFSET %s
        """,
        tuple(params) + (page["per_page"], page["offset"]),
    )
    items_by_donation = {}
    for item in fetch_all("SELECT * FROM FOOD_ITEM ORDER BY Donation_ID, Item_No"):
        items_by_donation.setdefault(item["Donation_ID"], []).append(item)
    return render_template(
        "donations.html", donations=rows, search=search, status=status, category=category,
        page=page, donors=fetch_all("SELECT Donor_ID,Name FROM DONOR ORDER BY Name"),
        categories=[r["Category"] for r in fetch_all("SELECT DISTINCT Category FROM FOOD_ITEM ORDER BY Category")],
        items_by_donation=items_by_donation,
    )


def _insert_items(cursor, donation_id, form):
    names = form.getlist("item_name")
    categories = form.getlist("category")
    quantities = form.getlist("quantity")
    units = form.getlist("unit")
    expiries = form.getlist("expiry_date")
    item_no = 0
    for name, cat, qty, unit, expiry in zip(names, categories, quantities, units, expiries):
        if name.strip():
            item_no += 1
            cursor.execute(
                "INSERT INTO FOOD_ITEM (Donation_ID,Item_No,Item_Name,Category,Quantity,Unit,Expiry_Date) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (donation_id, item_no, name.strip(), cat.strip(), qty, unit.strip(), expiry),
            )


@app.route("/donations/add", methods=["POST"])
@login_required("donor", "admin")
def add_donation():
    db = get_db()
    try:
        cursor = db.cursor()
        donation_id = next_id("FOOD_DONATION", "Donation_ID")
        cursor.execute(
            "INSERT INTO FOOD_DONATION (Donation_ID,Donor_ID,Donation_Date,Status) VALUES (%s,%s,%s,%s)",
            (donation_id, request.form["donor_id"], request.form["donation_date"],
             request.form.get("status") or "Available"),
        )
        _insert_items(cursor, donation_id, request.form)
        db.commit()
        flash("Donation and food items added successfully.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not add donation: {exc}", "error")
    finally:
        db.close()
    return redirect(request.referrer or url_for("donor_portal"))


@app.route("/donations/<int:donation_id>/edit", methods=["POST"])
@login_required("admin")
def edit_donation(donation_id):
    db = get_db()
    try:
        cursor = db.cursor()
        cursor.execute(
            "UPDATE FOOD_DONATION SET Donor_ID=%s, Donation_Date=%s, Status=%s WHERE Donation_ID=%s",
            (request.form["donor_id"], request.form["donation_date"], request.form["status"], donation_id),
        )
        if request.form.get("replace_items") == "1":
            cursor.execute("DELETE FROM FOOD_ITEM WHERE Donation_ID=%s", (donation_id,))
            _insert_items(cursor, donation_id, request.form)
        db.commit()
        flash("Donation updated.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not update donation: {exc}", "error")
    finally:
        db.close()
    return redirect(url_for("donations"))


@app.route("/donations/<int:donation_id>/cancel", methods=["POST"])
@login_required("donor", "admin")
def cancel_donation(donation_id):
    delivered = fetch_one(
        "SELECT COUNT(*) AS value FROM DELIVERY WHERE Donation_ID=%s AND Status='Delivered'",
        (donation_id,),
    )["value"]
    if delivered:
        flash("A delivered donation cannot be cancelled.", "error")
        return redirect(request.referrer or url_for("donor_portal"))
    try:
        execute("UPDATE FOOD_DONATION SET Status='Cancelled' WHERE Donation_ID=%s", (donation_id,))
        execute("UPDATE DELIVERY SET Status='Cancelled' WHERE Donation_ID=%s AND Status<>'Delivered'", (donation_id,))
        flash(f"Donation #{donation_id} cancelled.", "success")
    except Exception as exc:
        flash(f"Could not cancel donation: {exc}", "error")
    return redirect(request.referrer or url_for("donor_portal"))


@app.route("/donations/<int:donation_id>/delete", methods=["POST"])
@login_required("admin")
def delete_donation(donation_id):
    try:
        execute("DELETE FROM FOOD_DONATION WHERE Donation_ID=%s", (donation_id,))
        flash(f"Donation #{donation_id} deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete donation: {exc}", "error")
    return redirect(url_for("donations"))


# --------------------------------------------------------------------------- #
# Volunteers
# --------------------------------------------------------------------------- #
@app.route("/volunteers")
@login_required("admin")
def volunteers():
    search = request.args.get("q", "").strip()
    where, params = "", ()
    if search:
        where = " WHERE v.Name LIKE %s OR v.Vehicle_Type LIKE %s OR v.Phone LIKE %s"
        params = tuple([f"%{search}%"] * 3)
    rows = fetch_all(
        f"""
        SELECT v.*,
               COUNT(d.Delivery_ID) AS DeliveryCount,
               SUM(CASE WHEN d.Status='Delivered' THEN 1 ELSE 0 END) AS CompletedCount
        FROM VOLUNTEER v
        LEFT JOIN DELIVERY d ON d.Vol_ID=v.Vol_ID
        {where}
        GROUP BY v.Vol_ID,v.Name,v.Phone,v.Vehicle_Type ORDER BY v.Vol_ID
        """,
        params,
    )
    return render_template("volunteers.html", volunteers=rows, search=search)


@app.route("/volunteers/add", methods=["POST"])
@login_required("admin")
def add_volunteer():
    try:
        execute(
            "INSERT INTO VOLUNTEER (Vol_ID,Name,Phone,Vehicle_Type) VALUES (%s,%s,%s,%s)",
            (next_id("VOLUNTEER", "Vol_ID"), request.form["name"], request.form["phone"],
             request.form["vehicle_type"]),
        )
        flash("Volunteer added.", "success")
    except Exception as exc:
        flash(f"Could not add volunteer: {exc}", "error")
    return redirect(url_for("volunteers"))


@app.route("/volunteers/<int:vol_id>/edit", methods=["POST"])
@login_required("admin")
def edit_volunteer(vol_id):
    try:
        execute(
            "UPDATE VOLUNTEER SET Name=%s,Phone=%s,Vehicle_Type=%s WHERE Vol_ID=%s",
            (request.form["name"], request.form["phone"], request.form["vehicle_type"], vol_id),
        )
        flash("Volunteer updated.", "success")
    except Exception as exc:
        flash(f"Could not update volunteer: {exc}", "error")
    return redirect(url_for("volunteers"))


@app.route("/volunteers/<int:vol_id>/delete", methods=["POST"])
@login_required("admin")
def delete_volunteer(vol_id):
    try:
        execute("DELETE FROM VOLUNTEER WHERE Vol_ID=%s", (vol_id,))
        flash("Volunteer deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete volunteer (related deliveries exist): {exc}", "error")
    return redirect(url_for("volunteers"))


# --------------------------------------------------------------------------- #
# NGOs + phone management
# --------------------------------------------------------------------------- #
@app.route("/ngos")
@login_required("admin")
def ngos():
    search = request.args.get("q", "").strip()
    where, params = "", ()
    if search:
        where = " WHERE n.Name LIKE %s OR n.Address LIKE %s"
        params = tuple([f"%{search}%"] * 2)
    rows = fetch_all(
        f"""
        SELECT n.*,
               (SELECT GROUP_CONCAT(p.Phone SEPARATOR ', ') FROM NGO_PHONE p WHERE p.NGO_ID=n.NGO_ID) AS Phones,
               (SELECT COUNT(*) FROM DELIVERY d WHERE d.NGO_ID=n.NGO_ID AND d.Status='Delivered') AS Received
        FROM NGO n
        {where}
        ORDER BY n.NGO_ID
        """,
        params,
    )
    phone_rows = fetch_all("SELECT NGO_ID, Phone FROM NGO_PHONE ORDER BY NGO_ID, Phone")
    phones_by_ngo = {}
    for p in phone_rows:
        phones_by_ngo.setdefault(p["NGO_ID"], []).append(p["Phone"])
    return render_template("ngos.html", ngos=rows, phones_by_ngo=phones_by_ngo, search=search)


@app.route("/ngos/add", methods=["POST"])
@login_required("admin")
def add_ngo():
    try:
        execute(
            "INSERT INTO NGO (NGO_ID,Name,Address,Capacity) VALUES (%s,%s,%s,%s)",
            (next_id("NGO", "NGO_ID"), request.form["name"], request.form["address"],
             request.form["capacity"]),
        )
        flash("NGO added.", "success")
    except Exception as exc:
        flash(f"Could not add NGO: {exc}", "error")
    return redirect(url_for("ngos"))


@app.route("/ngos/<int:ngo_id>/edit", methods=["POST"])
@login_required("admin")
def edit_ngo(ngo_id):
    try:
        execute(
            "UPDATE NGO SET Name=%s,Address=%s,Capacity=%s WHERE NGO_ID=%s",
            (request.form["name"], request.form["address"], request.form["capacity"], ngo_id),
        )
        flash("NGO updated.", "success")
    except Exception as exc:
        flash(f"Could not update NGO: {exc}", "error")
    return redirect(url_for("ngos"))


@app.route("/ngos/<int:ngo_id>/delete", methods=["POST"])
@login_required("admin")
def delete_ngo(ngo_id):
    try:
        execute("DELETE FROM NGO WHERE NGO_ID=%s", (ngo_id,))
        flash("NGO deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete NGO (related deliveries exist): {exc}", "error")
    return redirect(url_for("ngos"))


@app.route("/ngos/<int:ngo_id>/phones/add", methods=["POST"])
@login_required("ngo", "admin")
def add_ngo_phone(ngo_id):
    phone = request.form.get("phone", "").strip()
    if not phone:
        flash("Phone number is required.", "error")
        return redirect(request.referrer or url_for("ngo_portal"))
    try:
        execute("INSERT INTO NGO_PHONE (NGO_ID,Phone) VALUES (%s,%s)", (ngo_id, phone))
        flash("Phone number added.", "success")
    except Exception as exc:
        flash(f"Could not add phone (already exists?): {exc}", "error")
    return redirect(request.referrer or url_for("ngo_portal"))


@app.route("/ngos/<int:ngo_id>/phones/delete", methods=["POST"])
@login_required("ngo", "admin")
def delete_ngo_phone(ngo_id):
    phone = request.form.get("phone", "")
    try:
        execute("DELETE FROM NGO_PHONE WHERE NGO_ID=%s AND Phone=%s", (ngo_id, phone))
        flash("Phone number removed.", "success")
    except Exception as exc:
        flash(f"Could not remove phone: {exc}", "error")
    return redirect(request.referrer or url_for("ngo_portal"))


# --------------------------------------------------------------------------- #
# Deliveries
# --------------------------------------------------------------------------- #
@app.route("/deliveries")
@login_required("admin")
def deliveries():
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    conditions, params = [], []
    if search:
        conditions.append("(dn.Name LIKE %s OR v.Name LIKE %s OR n.Name LIKE %s)")
        params += [f"%{search}%"] * 3
    if status:
        conditions.append("d.Status=%s")
        params.append(status)
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    total = fetch_one(f"""
        SELECT COUNT(*) AS value FROM DELIVERY d
        JOIN FOOD_DONATION fd ON fd.Donation_ID=d.Donation_ID
        JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
        JOIN VOLUNTEER v ON v.Vol_ID=d.Vol_ID
        JOIN NGO n ON n.NGO_ID=d.NGO_ID {where}
    """, tuple(params))["value"]
    page = paginate(total, 10)
    rows = fetch_all(
        f"""
        SELECT d.*, fd.Donation_Date, dn.Name AS DonorName, v.Name AS VolunteerName, n.Name AS NGOName
        FROM DELIVERY d
        JOIN FOOD_DONATION fd ON fd.Donation_ID=d.Donation_ID
        JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
        JOIN VOLUNTEER v ON v.Vol_ID=d.Vol_ID
        JOIN NGO n ON n.NGO_ID=d.NGO_ID
        {where}
        ORDER BY d.Delivery_ID DESC LIMIT %s OFFSET %s
        """,
        tuple(params) + (page["per_page"], page["offset"]),
    )
    available = fetch_all("""
        SELECT fd.Donation_ID, dn.Name
        FROM FOOD_DONATION fd JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
        WHERE fd.Status NOT IN ('Cancelled','Completed')
          AND NOT EXISTS (SELECT 1 FROM DELIVERY de WHERE de.Donation_ID=fd.Donation_ID)
        ORDER BY fd.Donation_ID
    """)
    return render_template(
        "deliveries.html", deliveries=rows, available=available, page=page,
        search=search, status=status,
        volunteers=fetch_all("SELECT Vol_ID,Name FROM VOLUNTEER ORDER BY Name"),
        ngos=fetch_all("SELECT NGO_ID,Name FROM NGO ORDER BY Name"),
    )


def _normalise_dt(value):
    value = (value or "").replace("T", " ").strip()
    return value or None


@app.route("/deliveries/add", methods=["POST"])
@login_required("admin")
def add_delivery():
    try:
        execute(
            "INSERT INTO DELIVERY (Delivery_ID,Donation_ID,Vol_ID,NGO_ID,Pickup_Time,Drop_Time,Status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (next_id("DELIVERY", "Delivery_ID"), request.form["donation_id"], request.form["vol_id"],
             request.form["ngo_id"], _normalise_dt(request.form.get("pickup_time")),
             _normalise_dt(request.form.get("drop_time")), request.form.get("status") or "Pending"),
        )
        flash("Delivery assigned successfully.", "success")
    except Exception as exc:
        flash(f"Could not assign delivery: {exc}", "error")
    return redirect(request.referrer or url_for("deliveries"))


@app.route("/deliveries/<int:delivery_id>/status", methods=["POST"])
@login_required("volunteer", "admin")
def update_delivery_status(delivery_id):
    user = current_user()
    owner = fetch_one("SELECT Vol_ID FROM DELIVERY WHERE Delivery_ID=%s", (delivery_id,))
    if not owner:
        flash("That delivery no longer exists.", "error")
        return redirect(url_for("volunteer_portal"))
    if user["role"] != "admin":
        active = session.get("portal_vol_id") or user["ref_id"]
        if owner["Vol_ID"] != active:
            flash("You can only update deliveries assigned to the active volunteer.", "error")
            return redirect(url_for("volunteer_portal"))
    status = request.form.get("status", "")
    if status not in DELIVERY_STATUSES:
        flash("Invalid delivery status.", "error")
        return redirect(request.referrer or url_for("volunteer_portal"))
    sets, params = ["Status=%s"], [status]
    if status in ("Picked Up", "In Transit", "Delivered"):
        sets.append("Pickup_Time=COALESCE(Pickup_Time, NOW())")
    if status == "Delivered":
        sets.append("Drop_Time=COALESCE(Drop_Time, NOW())")
    try:
        execute(f"UPDATE DELIVERY SET {', '.join(sets)} WHERE Delivery_ID=%s", tuple(params) + (delivery_id,))
        linked = fetch_one("SELECT Donation_ID FROM DELIVERY WHERE Delivery_ID=%s", (delivery_id,))
        if linked and status == "Delivered":
            execute("UPDATE FOOD_DONATION SET Status='Completed' WHERE Donation_ID=%s", (linked["Donation_ID"],))
        flash(f"Delivery #{delivery_id} set to '{status}'.", "success")
    except Exception as exc:
        flash(f"Could not update delivery: {exc}", "error")
    return redirect(request.referrer or url_for("volunteer_portal"))


@app.route("/deliveries/<int:delivery_id>/delete", methods=["POST"])
@login_required("admin")
def delete_delivery(delivery_id):
    try:
        execute("DELETE FROM DELIVERY WHERE Delivery_ID=%s", (delivery_id,))
        flash("Delivery deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete delivery: {exc}", "error")
    return redirect(url_for("deliveries"))


# --------------------------------------------------------------------------- #
# Reports + export
# --------------------------------------------------------------------------- #
@app.route("/reports")
@login_required("admin")
def reports():
    by_category = fetch_all("SELECT Category, COUNT(*) AS ItemCount, SUM(Quantity) AS Quantity FROM FOOD_ITEM GROUP BY Category ORDER BY Category")
    by_ngo = fetch_all("""
        SELECT n.Name, COUNT(d.Delivery_ID) AS DeliveryCount
        FROM NGO n LEFT JOIN DELIVERY d ON d.NGO_ID=n.NGO_ID GROUP BY n.NGO_ID,n.Name ORDER BY n.Name
    """)
    by_volunteer = fetch_all("""
        SELECT v.Name, COUNT(d.Delivery_ID) AS DeliveryCount,
               SUM(CASE WHEN d.Status='Delivered' THEN 1 ELSE 0 END) AS CompletedCount
        FROM VOLUNTEER v LEFT JOIN DELIVERY d ON d.Vol_ID=v.Vol_ID GROUP BY v.Vol_ID,v.Name ORDER BY v.Name
    """)
    expired = fetch_all("""
        SELECT f.Donation_ID,f.Item_No,f.Item_Name,f.Category,f.Quantity,f.Unit,f.Expiry_Date,
               DATEDIFF(f.Expiry_Date, CURDATE()) AS Days_Left
        FROM FOOD_ITEM f ORDER BY f.Expiry_Date
    """)
    monthly = fetch_all("""
        SELECT DATE_FORMAT(Donation_Date,'%Y-%m') AS Month, COUNT(*) AS count
        FROM FOOD_DONATION GROUP BY Month ORDER BY Month
    """)
    delivery_status = fetch_all("SELECT Status, COUNT(*) AS count FROM DELIVERY GROUP BY Status ORDER BY Status")
    return render_template(
        "reports.html", by_category=by_category, by_ngo=by_ngo, by_volunteer=by_volunteer,
        expired=expired, monthly=monthly, delivery_status=delivery_status,
    )


@app.route("/reports/export")
@login_required("admin")
def export_report():
    kind = request.args.get("type", "donations")
    exports = {
        "donations": (
            "SELECT d.Donation_ID, n.Name AS Donor, d.Donation_Date, d.Status, "
            "COUNT(i.Item_No) AS Items, COALESCE(SUM(i.Quantity),0) AS Quantity "
            "FROM FOOD_DONATION d JOIN DONOR n ON n.Donor_ID=d.Donor_ID "
            "LEFT JOIN FOOD_ITEM i ON i.Donation_ID=d.Donation_ID "
            "GROUP BY d.Donation_ID,n.Name,d.Donation_Date,d.Status ORDER BY d.Donation_ID",
            ["Donation_ID", "Donor", "Donation_Date", "Status", "Items", "Quantity"],
        ),
        "deliveries": (
            "SELECT d.Delivery_ID, d.Donation_ID, dn.Name AS Donor, v.Name AS Volunteer, "
            "n.Name AS NGO, d.Status, d.Pickup_Time, d.Drop_Time FROM DELIVERY d "
            "JOIN FOOD_DONATION fd ON fd.Donation_ID=d.Donation_ID "
            "JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID "
            "JOIN VOLUNTEER v ON v.Vol_ID=d.Vol_ID JOIN NGO n ON n.NGO_ID=d.NGO_ID "
            "ORDER BY d.Delivery_ID",
            ["Delivery_ID", "Donation_ID", "Donor", "Volunteer", "NGO", "Status", "Pickup_Time", "Drop_Time"],
        ),
        "expired": (
            "SELECT f.Donation_ID, f.Item_Name, f.Category, f.Quantity, f.Unit, f.Expiry_Date "
            "FROM FOOD_ITEM f ORDER BY f.Expiry_Date",
            ["Donation_ID", "Item_Name", "Category", "Quantity", "Unit", "Expiry_Date"],
        ),
        "ngos": (
            "SELECT n.NGO_ID, n.Name, n.Address, n.Capacity, "
            "(SELECT GROUP_CONCAT(p.Phone SEPARATOR ' | ') FROM NGO_PHONE p WHERE p.NGO_ID=n.NGO_ID) AS Phones "
            "FROM NGO n ORDER BY n.NGO_ID",
            ["NGO_ID", "Name", "Address", "Capacity", "Phones"],
        ),
    }
    if kind not in exports:
        flash("Unknown export type.", "error")
        return redirect(url_for("reports"))
    sql, headers = exports[kind]
    rows = fetch_all(sql)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([row.get(h) for h in headers])
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={kind}_report.csv"},
    )


# --------------------------------------------------------------------------- #
# Role portals
# --------------------------------------------------------------------------- #
DONOR_SELECT_SQL = "SELECT Donor_ID, Name, Donor_Type, Phone, Street, City FROM DONOR ORDER BY Name"


@app.route("/portal/donor")
@login_required("donor", "admin")
def donor_portal():
    """Show a donor picker until one is chosen, then that donor's dashboard."""
    donors = fetch_all(DONOR_SELECT_SQL)
    donor_id = session.get("portal_donor_id")
    donor = fetch_one("SELECT * FROM DONOR WHERE Donor_ID=%s", (donor_id,)) if donor_id else None
    if not donor:
        session.pop("portal_donor_id", None)
        return render_template("donor_select.html", donors=donors)
    my_donations = fetch_all("""
        SELECT d.Donation_ID, d.Donation_Date, d.Status,
               COUNT(i.Item_No) AS ItemCount, COALESCE(SUM(i.Quantity),0) AS TotalQuantity,
               COALESCE((SELECT dl.Status FROM DELIVERY dl WHERE dl.Donation_ID=d.Donation_ID), '-') AS DeliveryStatus
        FROM FOOD_DONATION d LEFT JOIN FOOD_ITEM i ON i.Donation_ID=d.Donation_ID
        WHERE d.Donor_ID=%s
        GROUP BY d.Donation_ID,d.Donation_Date,d.Status ORDER BY d.Donation_ID DESC
    """, (donor_id,))
    return render_template(
        "donor_portal.html", donor=donor, my_donations=my_donations, donor_id=donor_id,
        donors=donors,
        categories=[r["Category"] for r in fetch_all("SELECT DISTINCT Category FROM FOOD_ITEM ORDER BY Category")],
    )


@app.route("/portal/donor/select", methods=["POST"])
@login_required("donor", "admin")
def select_donor():
    """Validate the chosen Donor_ID and remember it for this session."""
    donor_id = request.form.get("donor_id", type=int)
    donor = fetch_one("SELECT Donor_ID, Name FROM DONOR WHERE Donor_ID=%s", (donor_id,)) if donor_id else None
    if not donor:
        flash("Please select a valid donor to continue.", "error")
        return redirect(url_for("donor_portal"))
    session["portal_donor_id"] = donor["Donor_ID"]
    flash(f"Now viewing the portal as {donor['Name']}.", "success")
    return redirect(url_for("donor_portal"))


@app.route("/portal/donor/switch", methods=["POST"])
@login_required("donor", "admin")
def switch_donor():
    """Forget the active donor and return to the picker."""
    session.pop("portal_donor_id", None)
    return redirect(url_for("donor_portal"))


VOLUNTEER_SELECT_SQL = "SELECT Vol_ID, Name, Phone, Vehicle_Type FROM VOLUNTEER ORDER BY Name"


@app.route("/portal/volunteer")
@login_required("volunteer", "admin")
def volunteer_portal():
    """Show a volunteer picker until one is chosen, then that volunteer's dashboard."""
    volunteers = fetch_all(VOLUNTEER_SELECT_SQL)
    vol_id = session.get("portal_vol_id")
    volunteer = fetch_one("SELECT * FROM VOLUNTEER WHERE Vol_ID=%s", (vol_id,)) if vol_id else None
    if not volunteer:
        session.pop("portal_vol_id", None)
        return render_template("volunteer_select.html", volunteers=volunteers)
    assignments = []
    history = []
    open_pickups = []
    if volunteer:
        assignments = fetch_all("""
            SELECT d.*, dn.Name AS DonorName, dn.Phone AS DonorPhone, dn.Street, dn.City,
                   n.Name AS NGOName, n.Address AS NGOAddress
            FROM DELIVERY d
            JOIN FOOD_DONATION fd ON fd.Donation_ID=d.Donation_ID
            JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
            JOIN NGO n ON n.NGO_ID=d.NGO_ID
            WHERE d.Vol_ID=%s AND d.Status NOT IN ('Delivered','Cancelled')
            ORDER BY d.Delivery_ID DESC
        """, (vol_id,))
        history = fetch_all("""
            SELECT d.*, n.Name AS NGOName FROM DELIVERY d JOIN NGO n ON n.NGO_ID=d.NGO_ID
            WHERE d.Vol_ID=%s AND d.Status IN ('Delivered','Cancelled') ORDER BY d.Delivery_ID DESC LIMIT 20
        """, (vol_id,))
        open_pickups = fetch_all("""
            SELECT fd.Donation_ID, dn.Name AS DonorName, dn.Phone AS DonorPhone, dn.Street, dn.City,
                   COUNT(i.Item_No) AS ItemCount, COALESCE(SUM(i.Quantity),0) AS Quantity
            FROM FOOD_DONATION fd
            JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
            LEFT JOIN FOOD_ITEM i ON i.Donation_ID=fd.Donation_ID
            WHERE fd.Status NOT IN ('Cancelled','Completed')
              AND NOT EXISTS (SELECT 1 FROM DELIVERY de WHERE de.Donation_ID=fd.Donation_ID)
            GROUP BY fd.Donation_ID, dn.Name, dn.Phone, dn.Street, dn.City
            ORDER BY fd.Donation_ID DESC
        """)
    return render_template(
        "volunteer_portal.html", volunteer=volunteer, assignments=assignments, history=history,
        open_pickups=open_pickups, vol_id=vol_id, volunteers=volunteers,
        ngos=fetch_all("SELECT NGO_ID,Name FROM NGO ORDER BY Name"),
    )


@app.route("/portal/volunteer/select", methods=["POST"])
@login_required("volunteer", "admin")
def select_volunteer():
    """Validate the chosen Vol_ID and remember it for this session."""
    vol_id = request.form.get("vol_id", type=int)
    volunteer = fetch_one("SELECT Vol_ID, Name FROM VOLUNTEER WHERE Vol_ID=%s", (vol_id,)) if vol_id else None
    if not volunteer:
        flash("Please select a valid volunteer to continue.", "error")
        return redirect(url_for("volunteer_portal"))
    session["portal_vol_id"] = volunteer["Vol_ID"]
    flash(f"Now viewing the portal as {volunteer['Name']}.", "success")
    return redirect(url_for("volunteer_portal"))


@app.route("/portal/volunteer/switch", methods=["POST"])
@login_required("volunteer", "admin")
def switch_volunteer():
    """Forget the active volunteer and return to the picker."""
    session.pop("portal_vol_id", None)
    return redirect(url_for("volunteer_portal"))


@app.route("/deliveries/claim", methods=["POST"])
@login_required("volunteer", "admin")
def claim_delivery():
    """Let a volunteer take an open donation by creating its delivery record."""
    user = current_user()
    donation_id = request.form.get("donation_id", type=int)
    ngo_id = request.form.get("ngo_id", type=int)
    if user["role"] == "admin":
        vol_id = request.form.get("vol_id", type=int)
    else:
        vol_id = session.get("portal_vol_id") or user["ref_id"]
    if not (donation_id and ngo_id and vol_id):
        flash("Select a donation and a destination NGO to take this delivery.", "error")
        return redirect(request.referrer or url_for("volunteer_portal"))
    if fetch_one("SELECT Delivery_ID FROM DELIVERY WHERE Donation_ID=%s", (donation_id,)):
        flash("That donation has already been taken by another volunteer.", "error")
        return redirect(request.referrer or url_for("volunteer_portal"))
    try:
        execute(
            "INSERT INTO DELIVERY (Delivery_ID,Donation_ID,Vol_ID,NGO_ID,Pickup_Time,Drop_Time,Status) "
            "VALUES (%s,%s,%s,%s,NULL,NULL,%s)",
            (next_id("DELIVERY", "Delivery_ID"), donation_id, vol_id, ngo_id, "Assigned"),
        )
        execute("UPDATE FOOD_DONATION SET Status='Assigned' WHERE Donation_ID=%s", (donation_id,))
        flash(f"You took donation #{donation_id}. Delivery is now assigned to you.", "success")
    except Exception as exc:
        flash(f"Could not take delivery: {exc}", "error")
    return redirect(request.referrer or url_for("volunteer_portal"))


@app.route("/portal/ngo")
@login_required("ngo", "admin")
def ngo_portal():
    ngo_id = request.args.get("ngo_id", type=int) or current_user()["ref_id"]
    ngo = fetch_one("SELECT * FROM NGO WHERE NGO_ID=%s", (ngo_id,)) if ngo_id else None
    phones, available, received = [], [], []
    if ngo:
        phones = fetch_all("SELECT Phone FROM NGO_PHONE WHERE NGO_ID=%s ORDER BY Phone", (ngo_id,))
        available = fetch_all("""
            SELECT fd.Donation_ID, dn.Name AS DonorName, fd.Donation_Date,
                   COUNT(i.Item_No) AS ItemCount, COALESCE(SUM(i.Quantity),0) AS Quantity
            FROM FOOD_DONATION fd
            JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
            LEFT JOIN FOOD_ITEM i ON i.Donation_ID=fd.Donation_ID
            WHERE fd.Status='Available'
              AND NOT EXISTS (SELECT 1 FROM DELIVERY de WHERE de.Donation_ID=fd.Donation_ID)
            GROUP BY fd.Donation_ID,dn.Name,fd.Donation_Date ORDER BY fd.Donation_ID DESC
        """)
        received = fetch_all("""
            SELECT d.Delivery_ID, d.Donation_ID, d.Status, dn.Name AS DonorName,
                   COALESCE(d.Drop_Time, d.Pickup_Time) AS Received_At,
                   (SELECT COALESCE(SUM(i.Quantity),0) FROM FOOD_ITEM i WHERE i.Donation_ID=d.Donation_ID) AS Quantity
            FROM DELIVERY d
            JOIN FOOD_DONATION fd ON fd.Donation_ID=d.Donation_ID
            JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
            WHERE d.NGO_ID=%s ORDER BY d.Delivery_ID DESC
        """, (ngo_id,))
    return render_template(
        "ngo_portal.html", ngo=ngo, phones=phones, available=available, received=received,
        ngo_id=ngo_id, ngos=fetch_all("SELECT NGO_ID,Name FROM NGO ORDER BY Name"),
    )


# --------------------------------------------------------------------------- #
# Admin console
# --------------------------------------------------------------------------- #
@app.route("/admin")
@login_required("admin")
def admin():
    stats = {
        "donors": fetch_one("SELECT COUNT(*) AS value FROM DONOR")["value"],
        "donations": fetch_one("SELECT COUNT(*) AS value FROM FOOD_DONATION")["value"],
        "volunteers": fetch_one("SELECT COUNT(*) AS value FROM VOLUNTEER")["value"],
        "ngos": fetch_one("SELECT COUNT(*) AS value FROM NGO")["value"],
        "deliveries": fetch_one("SELECT COUNT(*) AS value FROM DELIVERY")["value"],
        "items": fetch_one("SELECT COUNT(*) AS value FROM FOOD_ITEM")["value"],
        "phones": fetch_one("SELECT COUNT(*) AS value FROM NGO_PHONE")["value"],
        "users": fetch_one("SELECT COUNT(*) AS value FROM USERS")["value"],
    }
    users = fetch_all("SELECT User_ID,Username,Role,Ref_ID,Created_At FROM USERS ORDER BY User_ID")
    recent_donations = fetch_all("""
        SELECT CONCAT('Donation #', d.Donation_ID, ' by ', n.Name) AS Description,
               d.Donation_Date AS Happened, d.Status AS Status
        FROM FOOD_DONATION d JOIN DONOR n ON n.Donor_ID=d.Donor_ID
        ORDER BY d.Donation_Date DESC, d.Donation_ID DESC LIMIT 8
    """)
    recent_deliveries = fetch_all("""
        SELECT CONCAT('Delivery #', d.Delivery_ID, ' -> ', n.Name) AS Description,
               COALESCE(DATE(d.Pickup_Time), DATE(d.Drop_Time)) AS Happened, d.Status AS Status
        FROM DELIVERY d JOIN NGO n ON n.NGO_ID=d.NGO_ID
        WHERE COALESCE(d.Pickup_Time, d.Drop_Time) IS NOT NULL
        ORDER BY d.Delivery_ID DESC LIMIT 8
    """)
    activity = sorted(recent_donations + recent_deliveries,
                      key=lambda r: str(r["Happened"]), reverse=True)[:12]
    assignments = fetch_all("""
        SELECT fd.Donation_ID, dn.Name AS DonorName
        FROM FOOD_DONATION fd JOIN DONOR dn ON dn.Donor_ID=fd.Donor_ID
        WHERE fd.Status NOT IN ('Cancelled','Completed')
          AND NOT EXISTS (SELECT 1 FROM DELIVERY de WHERE de.Donation_ID=fd.Donation_ID)
        ORDER BY fd.Donation_ID DESC
    """)
    return render_template(
        "admin.html", stats=stats, users=users, activity=activity, roles=ROLES,
        assignments=assignments,
        volunteers=fetch_all("SELECT Vol_ID,Name FROM VOLUNTEER ORDER BY Name"),
        ngos=fetch_all("SELECT NGO_ID,Name FROM NGO ORDER BY Name"),
    )


@app.route("/admin/users/add", methods=["POST"])
@login_required("admin")
def add_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "")
    ref_id = request.form.get("ref_id") or None
    if not username or not password or role not in ROLES:
        flash("Username, password and a valid role are required.", "error")
        return redirect(url_for("admin"))
    try:
        execute(
            "INSERT INTO USERS (Username,Password_Hash,Role,Ref_ID) VALUES (%s,%s,%s,%s)",
            (username, generate_password_hash(password), role, ref_id),
        )
        flash(f"User '{username}' created.", "success")
    except Exception as exc:
        flash(f"Could not create user: {exc}", "error")
    return redirect(url_for("admin"))


@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@login_required("admin")
def delete_user(user_id):
    if user_id == current_user()["id"]:
        flash("You cannot delete your own account while logged in.", "error")
        return redirect(url_for("admin"))
    try:
        execute("DELETE FROM USERS WHERE User_ID=%s", (user_id,))
        flash("User deleted.", "success")
    except Exception as exc:
        flash(f"Could not delete user: {exc}", "error")
    return redirect(url_for("admin"))


@app.route("/admin/assign", methods=["POST"])
@login_required("admin")
def admin_assign():
    donation_id = request.form.get("donation_id")
    if not donation_id:
        flash("Select a donation to assign.", "error")
        return redirect(url_for("admin"))
    try:
        execute(
            "INSERT INTO DELIVERY (Delivery_ID,Donation_ID,Vol_ID,NGO_ID,Pickup_Time,Drop_Time,Status) "
            "VALUES (%s,%s,%s,%s,NULL,NULL,%s)",
            (next_id("DELIVERY", "Delivery_ID"), donation_id, request.form["vol_id"],
             request.form["ngo_id"], "Pending"),
        )
        execute("UPDATE FOOD_DONATION SET Status='Assigned' WHERE Donation_ID=%s", (donation_id,))
        flash("Volunteer and NGO assigned.", "success")
    except Exception as exc:
        flash(f"Could not assign: {exc}", "error")
    return redirect(url_for("admin"))


@app.route("/api/stats")
@login_required("admin")
def api_stats():
    """Small JSON endpoint used by dashboard charts for live refresh."""
    return {
        "donation_status": fetch_all("SELECT Status, COUNT(*) AS count FROM FOOD_DONATION GROUP BY Status"),
        "delivery_status": fetch_all("SELECT Status, COUNT(*) AS count FROM DELIVERY GROUP BY Status"),
        "category": fetch_all("SELECT Category, COUNT(*) AS count FROM FOOD_ITEM GROUP BY Category"),
    }


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="Page not found"), 404


@app.errorhandler(500)
def server_error(_error):
    return render_template("error.html", code=500, message="Something went wrong"), 500


if __name__ == "__main__":
    app.run(debug=True)
