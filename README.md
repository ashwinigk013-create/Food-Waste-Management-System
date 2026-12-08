# Food Waste Management System

An interactive Flask + MySQL/MariaDB web application that coordinates donors, food
donations, volunteers, NGOs and deliveries — with role-based portals, live dashboard
statistics and Chart.js analytics.

## Database

The schema implements the seven supplied entities:

- `DONOR`
- `FOOD_DONATION`
- `FOOD_ITEM`
- `VOLUNTEER`
- `NGO`
- `NGO_PHONE`
- `DELIVERY`

`FOOD_ITEM` uses `(Donation_ID, Item_No)` as its composite primary key. `DELIVERY.Donation_ID` has a unique constraint for the 1:1 donation-to-delivery relationship. `NGO_PHONE` is a separate relation keyed by `(NGO_ID, Phone)`.

The approved schema extension adds one auxiliary table, `USERS`, used purely for
credential storage and role-based access (passwords are stored as Werkzeug hashes):

```sql
CREATE TABLE USERS (
    User_ID INT AUTO_INCREMENT PRIMARY KEY,
    Username VARCHAR(50) NOT NULL UNIQUE,
    Password_Hash VARCHAR(255) NOT NULL,
    Role ENUM('admin','donor','volunteer','ngo') NOT NULL,
    Ref_ID INT NULL,
    Created_At TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

## Roles & demo accounts

| Username | Password | Role | Portal |
|----------|-------------|-----------|-------------------|
| admin | admin123 | admin | Full console |
| donor | donor123 | donor | Donor portal |
| volunteer | volunteer123 | volunteer | Volunteer portal |
| ngo | ngo123 | ngo | NGO portal |

Seed the accounts (idempotent) after loading the schema:

```bat
python seed_users.py
```

## Features

- Landing page, role-aware login and responsive sidebar navigation.
- Clickable dashboard statistics that open the matching filtered records, plus
  monthly donation, food-category and delivery-status charts built from live data.
- Donor portal: register multi-item donations, track status, cancel eligible donations.
- Volunteer portal: accept/update deliveries, view pickup & NGO details, history.
- NGO portal: available donations, received food, capacity indicator, phone management.
- Admin console: manage all seven tables, assign volunteers/NGOs, manage users,
  export CSV reports, and monitor recent activity.
- Food expiry alerts, category filters, progress indicators, toast notifications,
  confirmation dialogs, pagination and instant client-side search.

## Setup

1. Start MySQL/MariaDB.
2. Create and populate the database:

   ```bat
   C:\xampp\mysql\bin\mysql.exe -u root -e "source C:/path/to/RDMS_PROJECT/schema.sql"
   C:\xampp\mysql\bin\mysql.exe -u root -e "source C:/path/to/RDMS_PROJECT/dataset.sql"
   ```

3. Install dependencies:

   ```bat
   pip install -r requirements.txt
   ```

4. Run the website:

   ```bat
   python app.py
   ```

Open `http://127.0.0.1:5000`.

Database settings can be overridden with `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_DATABASE`.
