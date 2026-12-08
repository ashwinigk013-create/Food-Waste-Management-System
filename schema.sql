CREATE DATABASE IF NOT EXISTS food_waste_management
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE food_waste_management;

CREATE TABLE IF NOT EXISTS DONOR (
    Donor_ID INT PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Donor_Type VARCHAR(30) NOT NULL,
    Phone VARCHAR(20) NOT NULL,
    Street VARCHAR(100) NOT NULL,
    City VARCHAR(50) NOT NULL,
    Pincode VARCHAR(10) NOT NULL
);

CREATE TABLE IF NOT EXISTS FOOD_DONATION (
    Donation_ID INT PRIMARY KEY,
    Donor_ID INT NOT NULL,
    Donation_Date DATE NOT NULL,
    Status VARCHAR(30) NOT NULL,
    CONSTRAINT fk_donation_donor
        FOREIGN KEY (Donor_ID) REFERENCES DONOR(Donor_ID)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS FOOD_ITEM (
    Donation_ID INT NOT NULL,
    Item_No INT NOT NULL,
    Item_Name VARCHAR(100) NOT NULL,
    Category VARCHAR(30) NOT NULL,
    Quantity DECIMAL(10,2) NOT NULL,
    Unit VARCHAR(20) NOT NULL,
    Expiry_Date DATE NOT NULL,
    PRIMARY KEY (Donation_ID, Item_No),
    CONSTRAINT fk_item_donation
        FOREIGN KEY (Donation_ID) REFERENCES FOOD_DONATION(Donation_ID)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_item_quantity CHECK (Quantity > 0)
);

CREATE TABLE IF NOT EXISTS VOLUNTEER (
    Vol_ID INT PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Phone VARCHAR(20) NOT NULL,
    Vehicle_Type VARCHAR(30) NOT NULL
);

CREATE TABLE IF NOT EXISTS NGO (
    NGO_ID INT PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Address VARCHAR(200) NOT NULL,
    Capacity DECIMAL(10,2) NOT NULL,
    CONSTRAINT chk_ngo_capacity CHECK (Capacity >= 0)
);

CREATE TABLE IF NOT EXISTS NGO_PHONE (
    NGO_ID INT NOT NULL,
    Phone VARCHAR(20) NOT NULL,
    PRIMARY KEY (NGO_ID, Phone),
    CONSTRAINT fk_ngophone_ngo
        FOREIGN KEY (NGO_ID) REFERENCES NGO(NGO_ID)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS DELIVERY (
    Delivery_ID INT PRIMARY KEY,
    Donation_ID INT NOT NULL,
    Vol_ID INT NOT NULL,
    NGO_ID INT NOT NULL,
    Pickup_Time DATETIME NULL,
    Drop_Time DATETIME NULL,
    Status VARCHAR(30) NOT NULL,
    UNIQUE KEY uq_delivery_donation (Donation_ID),
    CONSTRAINT fk_delivery_donation
        FOREIGN KEY (Donation_ID) REFERENCES FOOD_DONATION(Donation_ID)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_delivery_volunteer
        FOREIGN KEY (Vol_ID) REFERENCES VOLUNTEER(Vol_ID)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_delivery_ngo
        FOREIGN KEY (NGO_ID) REFERENCES NGO(NGO_ID)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

-- ---------------------------------------------------------------------------
-- Application login accounts (approved additive extension).
-- Separate from the seven core entities; the relational design above is
-- unchanged. Ref_ID optionally links an account to DONOR/Volunteer/NGO rows.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS USERS (
    User_ID INT AUTO_INCREMENT PRIMARY KEY,
    Username VARCHAR(50) NOT NULL UNIQUE,
    Password_Hash VARCHAR(255) NOT NULL,
    Role ENUM('admin','donor','volunteer','ngo') NOT NULL,
    Ref_ID INT NULL,
    Created_At TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
