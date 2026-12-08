from pathlib import Path
from datetime import date, datetime, time, timedelta
import random

DONORS = [
    ("Aarav Patel", "Individual", "9876501001", "14 MG Road", "Pune", "411001"),
    ("Meera Sharma", "Individual", "9876501002", "28 Lake View", "Mumbai", "400001"),
    ("Green Leaf Hotel", "Restaurant", "9876501003", "10 Market Street", "Pune", "411002"),
    ("Sunrise Caterers", "Catering", "9876501004", "42 Station Road", "Nashik", "422001"),
    ("Ananya Kulkarni", "Individual", "9876501005", "8 Hill Road", "Mumbai", "400050"),
    ("Royal Oak Restaurant", "Restaurant", "9876501006", "19 Park Lane", "Nagpur", "440001"),
    ("Fresh Basket Stores", "Retail", "9876501007", "33 Central Avenue", "Pune", "411038"),
    ("Rohan Deshmukh", "Individual", "9876501008", "51 Riverside", "Nashik", "422003"),
    ("Taste Haven", "Restaurant", "9876501009", "7 Civic Centre", "Nagpur", "440010"),
    ("Community Kitchen Trust", "Organization", "9876501010", "60 Temple Road", "Pune", "411009"),
    ("Divya Nair", "Individual", "9876501011", "22 Palm Avenue", "Mumbai", "400054"),
    ("Saffron Events", "Catering", "9876501012", "35 Ring Road", "Nagpur", "440015"),
    ("Harshad Joshi", "Individual", "9876501013", "17 College Road", "Nashik", "422005"),
    ("Urban Harvest Cafe", "Restaurant", "9876501014", "44 Commerce Street", "Pune", "411016"),
    ("Helping Hands Society", "Organization", "9876501015", "12 Gandhi Nagar", "Mumbai", "400022"),
]

VOLUNTEERS = [
    ("Kabir Singh", "9890102001", "Two Wheeler"),
    ("Isha Rao", "9890102002", "Car"),
    ("Nikhil Gupta", "9890102003", "Van"),
    ("Sara Khan", "9890102004", "Two Wheeler"),
    ("Vikram Reddy", "9890102005", "Truck"),
    ("Tanya Bhosale", "9890102006", "Car"),
    ("Arjun Mehta", "9890102007", "Van"),
    ("Pooja Iyer", "9890102008", "Two Wheeler"),
    ("Rahul Verma", "9890102009", "Car"),
    ("Neha Kapoor", "9890102010", "Van"),
    ("Aditya Pillai", "9890102011", "Truck"),
    ("Zara Fernandes", "9890102012", "Two Wheeler"),
]

NGOS = [
    ("Hope Food Foundation", "5 Civil Lines, Pune", "1200.00"),
    ("Annadan Community", "18 Railway Colony, Mumbai", "900.00"),
    ("Seva Street Kitchen", "27 College Road, Nashik", "750.00"),
    ("Happy Plates Trust", "9 Station Road, Nagpur", "1000.00"),
    ("Maitri Shelter", "31 Lake Road, Pune", "650.00"),
    ("Dignity Centre", "14 West Avenue, Mumbai", "800.00"),
    ("Nourish Neighbors", "22 Market Yard, Nashik", "700.00"),
    ("Food For All", "40 Gandhi Marg, Nagpur", "1100.00"),
]

PHONE_NUMBERS = [
    ("9890203001", "9890203002"), ("9890203003",), ("9890203004", "9890203005"),
    ("9890203006", "9890203007"), ("9890203008",), ("9890203009", "9890203010"),
    ("9890203011", "9890203012"), ("9890203013", "9890203014"),
]

FOOD_SETS = [
    ("Cooked Rice", "Staples", "kg"),
    ("Vegetable Pulao", "Staples", "kg"),
    ("Chapati", "Staples", "pieces"),
    ("Dal Tadka", "Prepared", "kg"),
    ("Mixed Vegetable Curry", "Prepared", "kg"),
    ("Paneer Curry", "Prepared", "kg"),
    ("Fresh Bread", "Bakery", "loaves"),
    ("Fruit Pack", "Fruits", "kg"),
    ("Bananas", "Fruits", "kg"),
    ("Apples", "Fruits", "kg"),
    ("Milk Packets", "Dairy", "litres"),
    ("Yogurt", "Dairy", "kg"),
    ("Egg Curry", "Prepared", "kg"),
    ("Sandwiches", "Snacks", "pieces"),
    ("Vegetable Biryani", "Staples", "kg"),
]

# Multi-year window: the data is spread across six different years.
START_DATE = date(2021, 1, 1)
END_DATE = date(2026, 12, 8)
DONATION_COUNT = 420
RNG = random.Random(20261208)  # fixed seed so the dataset is reproducible


def sql_string(value):
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def pick_donation_status(age_days):
    """Older donations are more likely to be finished; recent ones are still open."""
    if age_days > 120:
        return RNG.choices(["Completed", "Cancelled", "Collected"], [0.80, 0.10, 0.10])[0]
    if age_days > 30:
        return RNG.choices(["Completed", "Collected", "Assigned"], [0.55, 0.30, 0.15])[0]
    return RNG.choices(["Available", "Assigned"], [0.60, 0.40])[0]


def pick_delivery_status(donation_status):
    """Every donation keeps the 1:1 link to a single delivery row."""
    if donation_status == "Completed":
        return "Delivered"
    if donation_status == "Cancelled":
        return "Cancelled"
    if donation_status == "Collected":
        return RNG.choice(["Picked Up", "In Transit", "Delivered"])
    if donation_status == "Assigned":
        return "Assigned"
    return "Pending"


def delivery_times(delivery_status, day):
    if delivery_status in ("Pending", "Assigned", "Cancelled"):
        return None, None
    pickup = datetime.combine(day, time(9, 30)) + timedelta(hours=RNG.randint(0, 5))
    if delivery_status == "Delivered":
        return pickup, pickup + timedelta(hours=RNG.randint(2, 5))
    return pickup, None


def main():
    lines = [
        "CREATE DATABASE IF NOT EXISTS food_waste_management",
        "  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
        "USE food_waste_management;",
        "SET FOREIGN_KEY_CHECKS = 0;",
        "DELETE FROM DELIVERY;",
        "DELETE FROM NGO_PHONE;",
        "DELETE FROM NGO;",
        "DELETE FROM VOLUNTEER;",
        "DELETE FROM FOOD_ITEM;",
        "DELETE FROM FOOD_DONATION;",
        "DELETE FROM DONOR;",
        "SET FOREIGN_KEY_CHECKS = 1;",
        "",
        "INSERT INTO DONOR (Donor_ID, Name, Donor_Type, Phone, Street, City, Pincode) VALUES",
    ]
    donor_rows = []
    for i, donor in enumerate(DONORS, 1):
        row = [str(i), *(sql_string(v) for v in donor)]
        donor_rows.append("(" + ", ".join(row) + ")")
    lines.append(",\n".join(donor_rows) + ";")

    # ---- Donations (random donor, random date across the multi-year window) ----
    lines += ["", "INSERT INTO FOOD_DONATION (Donation_ID, Donor_ID, Donation_Date, Status) VALUES"]
    donation_rows, donation_statuses, donation_days = [], {}, {}
    span_days = (END_DATE - START_DATE).days
    for i in range(1, DONATION_COUNT + 1):
        donor_id = RNG.randint(1, len(DONORS))
        day = START_DATE + timedelta(days=RNG.randint(0, span_days))
        status = pick_donation_status((END_DATE - day).days)
        donation_statuses[i] = status
        donation_days[i] = day
        donation_rows.append(f"({i}, {donor_id}, {sql_string(day)}, {sql_string(status)})")
    lines.append(",\n".join(donation_rows) + ";")

    # ---- Food items (1-4 per donation) ----
    lines += ["", "INSERT INTO FOOD_ITEM (Donation_ID, Item_No, Item_Name, Category, Quantity, Unit, Expiry_Date) VALUES"]
    item_rows, item_count = [], 0
    for donation_id in range(1, DONATION_COUNT + 1):
        day = donation_days[donation_id]
        for item_no in range(1, RNG.randint(1, 4) + 1):
            item_count += 1
            name, category, unit = RNG.choice(FOOD_SETS)
            quantity = round(RNG.uniform(3, 30), 2)
            expiry = day + timedelta(days=RNG.randint(2, 25))
            item_rows.append(
                f"({donation_id}, {item_no}, {sql_string(name)}, {sql_string(category)}, "
                f"{quantity:.2f}, {sql_string(unit)}, {sql_string(expiry)})"
            )
    lines.append(",\n".join(item_rows) + ";")

    lines += ["", "INSERT INTO VOLUNTEER (Vol_ID, Name, Phone, Vehicle_Type) VALUES"]
    volunteer_rows = []
    for i, volunteer in enumerate(VOLUNTEERS, 1):
        volunteer_rows.append("(" + ", ".join([str(i), *(sql_string(v) for v in volunteer)]) + ")")
    lines.append(",\n".join(volunteer_rows) + ";")

    lines += ["", "INSERT INTO NGO (NGO_ID, Name, Address, Capacity) VALUES"]
    ngo_rows = []
    for i, ngo in enumerate(NGOS, 1):
        ngo_rows.append("(" + ", ".join([str(i), *(sql_string(v) for v in ngo)]) + ")")
    lines.append(",\n".join(ngo_rows) + ";")

    lines += ["", "INSERT INTO NGO_PHONE (NGO_ID, Phone) VALUES"]
    phone_rows = []
    for ngo_id, phones in enumerate(PHONE_NUMBERS, 1):
        for phone in phones:
            phone_rows.append(f"({ngo_id}, {sql_string(phone)})")
    lines.append(",\n".join(phone_rows) + ";")

    # ---- Deliveries: exactly one per donation (keeps the 1:1 relationship) ----
    lines += ["", "INSERT INTO DELIVERY (Delivery_ID, Donation_ID, Vol_ID, NGO_ID, Pickup_Time, Drop_Time, Status) VALUES"]
    delivery_rows = []
    for donation_id in range(1, DONATION_COUNT + 1):
        volunteer_id = RNG.randint(1, len(VOLUNTEERS))
        ngo_id = RNG.randint(1, len(NGOS))
        status = pick_delivery_status(donation_statuses[donation_id])
        pickup, drop = delivery_times(status, donation_days[donation_id])
        pickup_sql = sql_string(pickup.strftime("%Y-%m-%d %H:%M:%S")) if pickup else "NULL"
        drop_sql = sql_string(drop.strftime("%Y-%m-%d %H:%M:%S")) if drop else "NULL"
        delivery_rows.append(
            f"({donation_id}, {donation_id}, {volunteer_id}, {ngo_id}, {pickup_sql}, {drop_sql}, {sql_string(status)})"
        )
    lines.append(",\n".join(delivery_rows) + ";")

    Path("dataset.sql").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"Generated dataset.sql: {len(DONORS)} donors, {DONATION_COUNT} donations "
        f"({START_DATE}..{END_DATE}), {item_count} food items, {len(VOLUNTEERS)} volunteers, "
        f"{len(NGOS)} NGOs, {len(phone_rows)} NGO phone rows, {DONATION_COUNT} deliveries."
    )


if __name__ == "__main__":
    main()
