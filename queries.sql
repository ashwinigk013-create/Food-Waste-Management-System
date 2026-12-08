-- Counts
SELECT COUNT(*) AS Total_Donors FROM DONOR;
SELECT COUNT(*) AS Total_Donations FROM FOOD_DONATION;
SELECT COUNT(*) AS Total_Food_Items FROM FOOD_ITEM;
SELECT COUNT(*) AS Total_Deliveries FROM DELIVERY;

-- Donations with donor details
SELECT d.Donation_ID, n.Name AS DonorName, d.Donation_Date, d.Status
FROM FOOD_DONATION d
INNER JOIN DONOR n ON n.Donor_ID=d.Donor_ID
ORDER BY d.Donation_Date DESC;

-- Total quantity by food category
SELECT Category, COUNT(*) AS ItemCount, SUM(Quantity) AS TotalQuantity
FROM FOOD_ITEM
GROUP BY Category
HAVING SUM(Quantity) > 0
ORDER BY TotalQuantity DESC;

-- NGO deliveries
SELECT n.Name, COUNT(dl.Delivery_ID) AS DeliveryCount
FROM NGO n
LEFT JOIN DELIVERY dl ON dl.NGO_ID=n.NGO_ID
GROUP BY n.NGO_ID, n.Name
ORDER BY DeliveryCount DESC;

-- Volunteer deliveries
SELECT v.Name, COUNT(dl.Delivery_ID) AS DeliveryCount
FROM VOLUNTEER v
INNER JOIN DELIVERY dl ON dl.Vol_ID=v.Vol_ID
GROUP BY v.Vol_ID, v.Name;

-- Donations without an assigned delivery
SELECT fd.Donation_ID, fd.Donation_Date
FROM FOOD_DONATION fd
WHERE NOT EXISTS (
    SELECT 1 FROM DELIVERY dl WHERE dl.Donation_ID=fd.Donation_ID
);

-- NGO multivalued phone numbers
SELECT n.NGO_ID, n.Name, p.Phone
FROM NGO n
INNER JOIN NGO_PHONE p ON p.NGO_ID=n.NGO_ID
ORDER BY n.NGO_ID, p.Phone;
