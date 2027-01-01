"""Insert demo data for the first local run. Safe to run more than once."""

import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import mysql.connector
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "food_donation_db"),
    "charset": "utf8mb4",
}


def get_or_create_organization(cursor, name, org_type, email, phone, address, contact, verification):
    cursor.execute("SELECT organization_id FROM ORGANIZATION WHERE email=%s", (email,))
    row = cursor.fetchone()
    if row:
        organization_id = row[0]
        cursor.execute(
            """UPDATE ORGANIZATION SET name=%s, organization_type=%s, phone=%s,
                      address=%s, contact_person=%s, verification_status=%s,
                      account_status='active'
               WHERE organization_id=%s""",
            (name, org_type, phone, address, contact, verification, organization_id),
        )
        return organization_id
    cursor.execute(
        """INSERT INTO ORGANIZATION
           (name, organization_type, email, phone, address, contact_person,
            verification_status, account_status)
           VALUES (%s,%s,%s,%s,%s,%s,%s,'active')""",
        (name, org_type, email, phone, address, contact, verification),
    )
    return cursor.lastrowid


def get_or_create_user(cursor, organization_id, name, email, password, role):
    cursor.execute("SELECT user_id FROM `USER` WHERE email=%s", (email,))
    row = cursor.fetchone()
    password_hash = generate_password_hash(password)
    if row:
        user_id = row[0]
        cursor.execute(
            """UPDATE `USER` SET organization_id=%s, name=%s, password_hash=%s,
                      role=%s, status='active' WHERE user_id=%s""",
            (organization_id, name, password_hash, role, user_id),
        )
        return user_id
    cursor.execute(
        """INSERT INTO `USER`
           (organization_id, name, email, password_hash, role, status)
           VALUES (%s,%s,%s,%s,%s,'active')""",
        (organization_id, name, email, password_hash, role),
    )
    return cursor.lastrowid


def main():
    connection = mysql.connector.connect(**DB_CONFIG)
    cursor = connection.cursor()
    try:
        # Demo administrator and one example donor account.
        admin_user_id = get_or_create_user(cursor, None, "System Administrator", "admin@foodbridge.local", "Admin@12345", "admin")

        donor_id = get_or_create_organization(
            cursor, "Green Table Restaurant", "restaurant", "donor@foodbridge.local",
            "+8801700000001", "Dhanmondi, Dhaka", "Nadia Rahman", "approved",
        )
        get_or_create_user(cursor, donor_id, "Nadia Rahman", "donor@foodbridge.local", "Donor@12345", "donor")

        recipient_id = get_or_create_organization(
            cursor, "Community Care Shelter", "shelter", "recipient@foodbridge.local",
            "+8801700000002", "Mohammadpur, Dhaka", "Farhan Ahmed", "approved",
        )
        get_or_create_user(cursor, recipient_id, "Farhan Ahmed", "recipient@foodbridge.local", "Recipient@12345", "recipient")

        # Approved demo volunteers remain available for assignment testing; public applications are managed in the Volunteers page.
        volunteers = [
            ("Ayesha Karim", "ayesha.volunteer@foodbridge.local", "+8801711000001", "Dhanmondi, Dhaka", "Morning", "Sunday, Tuesday, Thursday"),
            ("Rafi Hasan", "rafi.volunteer@foodbridge.local", "+8801711000002", "Mohammadpur, Dhaka", "Afternoon", "Monday, Wednesday, Friday"),
            ("Tania Islam", "tania.volunteer@foodbridge.local", "+8801711000003", "Lalmatia, Dhaka", "Evening", "Saturday, Sunday"),
        ]
        volunteer_ids = []
        for name, email, phone, address, hours, days in volunteers:
            cursor.execute("SELECT volunteer_id FROM VOLUNTEER WHERE email=%s", (email,))
            row = cursor.fetchone()
            if row:
                volunteer_id = row[0]
                cursor.execute(
                    """UPDATE VOLUNTEER SET name=%s, phone=%s, address=%s,
                              working_hour=%s, available_days=%s, volunteer_status='approved'
                       WHERE volunteer_id=%s""",
                    (name, phone, address, hours, days, volunteer_id),
                )
            else:
                cursor.execute(
                    """INSERT INTO VOLUNTEER
                       (name,email,phone,address,working_hour,available_days,volunteer_status)
                       VALUES (%s,%s,%s,%s,%s,%s,'approved')""",
                    (name, email, phone, address, hours, days),
                )
                volunteer_id = cursor.lastrowid
            volunteer_ids.append(volunteer_id)

        # Volunteer skills are a separate relation in the supplied ER diagram.
        skills = [(volunteer_ids[0], "Food handling"), (volunteer_ids[0], "Packing"),
                  (volunteer_ids[1], "Driving"), (volunteer_ids[1], "Food handling"),
                  (volunteer_ids[2], "Inventory"), (volunteer_ids[2], "Packing")]
        cursor.executemany("INSERT IGNORE INTO VOLUNTEER_SKILLS (volunteer_id,skill) VALUES (%s,%s)", skills)

        locations = [
            ("Dhanmondi Collection Point", "Road 7, Dhanmondi, Dhaka", "Dhanmondi", 23.7465, 90.3760, "01700000011", "08:00 AM - 08:00 PM", "available"),
            ("Mohammadpur Community Hub", "Town Hall Road, Mohammadpur, Dhaka", "Mohammadpur", 23.7662, 90.3588, "01700000012", "09:00 AM - 06:00 PM", "available"),
            ("Lalmatia Food Centre", "Block C, Lalmatia, Dhaka", "Lalmatia", 23.7580, 90.3695, "01700000013", "08:00 AM - 07:00 PM", "available"),
        ]
        for location in locations:
            cursor.execute("SELECT location_id FROM LOCATION WHERE location_name=%s", (location[0],))
            if not cursor.fetchone():
                cursor.execute(
                    """INSERT INTO LOCATION
                       (location_name,full_address,area,latitude,longitude,contact_info,operating_hours,status)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", location,
                )

        cursor.execute("INSERT IGNORE INTO FOOD_CATEGORY (category_name) VALUES ('Prepared Meals')")
        cursor.execute("SELECT category_id FROM FOOD_CATEGORY WHERE category_name='Prepared Meals'")
        category_id = cursor.fetchone()[0]

        cursor.execute(
            "SELECT listing_id FROM FOOD_LISTING WHERE organization_id=%s AND food_name='Vegetable Rice Meal'",
            (donor_id,),
        )
        listing_row = cursor.fetchone()
        if listing_row:
            listing_id = listing_row[0]
        else:
            cursor.execute(
                """INSERT INTO FOOD_LISTING
                   (organization_id,category_id,food_name,description,quantity_total,
                    quantity_available,unit,prepared_at,expiry_at,pickup_start,pickup_end,status)
                   VALUES (%s,%s,'Vegetable Rice Meal','Freshly prepared sample meal for pickup',
                           %s,%s,'meal',NOW(),DATE_ADD(NOW(), INTERVAL 1 DAY),
                           NOW(),DATE_ADD(NOW(), INTERVAL 12 HOUR),'available')""",
                (donor_id, category_id, Decimal("30.00"), Decimal("30.00")),
            )
            listing_id = cursor.lastrowid

        cursor.execute(
            """SELECT request_id FROM DONATION_REQUEST
               WHERE listing_id=%s AND recipient_organization_id=%s AND status='approved' LIMIT 1""",
            (listing_id, recipient_id),
        )
        request_row = cursor.fetchone()
        if request_row:
            request_id = request_row[0]
        else:
            cursor.execute(
                """INSERT INTO DONATION_REQUEST
                   (listing_id,recipient_organization_id,requested_quantity,status,reviewed_at)
                   VALUES (%s,%s,20,'approved',NOW())""",
                (listing_id, recipient_id),
            )
            request_id = cursor.lastrowid

        cursor.execute("SELECT allocation_id,allocated_quantity FROM ALLOCATION WHERE request_id=%s", (request_id,))
        allocation_row = cursor.fetchone()
        allocation_id = allocation_row[0] if allocation_row else None
        allocation_created = False
        if not allocation_row:
            cursor.execute("SELECT quantity_available FROM FOOD_LISTING WHERE listing_id=%s", (listing_id,))
            available_row = cursor.fetchone()
            if available_row and Decimal(str(available_row[0])) >= Decimal("20.00"):
                cursor.execute(
                    "INSERT INTO ALLOCATION (request_id,allocated_quantity) VALUES (%s,20)",
                    (request_id,),
                )
                allocation_id = cursor.lastrowid
                allocation_created = True
                # Reduce available quantity only when this script creates the sample allocation.
                # Re-running the seed script must not reset a user's later quantity changes.
                cursor.execute(
                    """UPDATE FOOD_LISTING
                       SET status=IF(quantity_available<=20,'reserved','available'),
                           quantity_available=GREATEST(quantity_available-20,0)
                       WHERE listing_id=%s""",
                    (listing_id,),
                )
            else:
                # Do not leave an approved request without an allocation if the demo listing
                # has already been used up or reduced by the student.
                cursor.execute("UPDATE DONATION_REQUEST SET status='pending',reviewed_at=NULL WHERE request_id=%s", (request_id,))

        # Keep the demo listing's expiry current without changing its quantities or reactivating
        # a listing that the donor deliberately removed.
        cursor.execute(
            """UPDATE FOOD_LISTING SET prepared_at=NOW(),expiry_at=DATE_ADD(NOW(),INTERVAL 1 DAY),
                       status=CASE WHEN status='inactive' THEN 'inactive' WHEN quantity_available>0 THEN 'available' ELSE 'reserved' END
               WHERE listing_id=%s""",
            (listing_id,),
        )
        cursor.execute("SELECT status FROM FOOD_LISTING WHERE listing_id=%s", (listing_id,))
        demo_listing_active = cursor.fetchone()[0] != 'inactive'

        # Sample requirement and a small donor pledge for the monetary-donation feature.
        cursor.execute("SELECT requirement_id FROM FOOD_REQUIREMENT WHERE recipient_organization_id=%s AND food_name='Rice' LIMIT 1", (recipient_id,))
        requirement_row = cursor.fetchone()
        if requirement_row:
            requirement_id = requirement_row[0]
        else:
            cursor.execute(
                """INSERT INTO FOOD_REQUIREMENT
                   (recipient_organization_id,food_name,quantity_needed,unit,estimated_unit_cost_bdt,needed_by,status)
                   VALUES (%s,'Rice',50,'kg',60,DATE_ADD(CURDATE(),INTERVAL 7 DAY),'open')""",
                (recipient_id,),
            )
            requirement_id = cursor.lastrowid
        cursor.execute("SELECT donation_id FROM MONEY_DONATION WHERE requirement_id=%s AND donor_organization_id=%s AND pledge_status='pledged' LIMIT 1", (requirement_id,donor_id))
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO MONEY_DONATION(requirement_id,donor_organization_id,pledge_amount_bdt,pledge_status) VALUES (%s,%s,500,'pledged')",
                (requirement_id,donor_id),
            )

        # Add one simple upcoming volunteer assignment and pickup for demonstration.
        # Ayesha is seeded as available on Tuesday mornings.
        today = date.today()
        days_until_tuesday = (1 - today.weekday()) % 7
        if days_until_tuesday == 0:
            days_until_tuesday = 7
        demo_date = today + timedelta(days=days_until_tuesday)
        demo_time_slot = "Morning (08:00-12:00)"
        cursor.execute("SELECT location_id,status FROM LOCATION WHERE location_name='Dhanmondi Collection Point' LIMIT 1")
        demo_location_row = cursor.fetchone()
        demo_location_id = demo_location_row[0] if demo_location_row and demo_location_row[1] != 'closed' else None
        demo_assignment_id = None
        if demo_location_id:
            cursor.execute(
                """SELECT va.assignment_id FROM VOLUNTEER_ASSIGNMENT va
                   JOIN VOLUNTEER v ON v.volunteer_id=va.volunteer_id
                   WHERE va.location_id=%s AND va.assignment_date=%s AND va.time_slot=%s
                     AND va.status='active' AND v.volunteer_status='approved' LIMIT 1""",
                (demo_location_id, demo_date, demo_time_slot),
            )
            existing_location_slot = cursor.fetchone()
            if existing_location_slot:
                demo_assignment_id = existing_location_slot[0]
            else:
                cursor.execute(
                    """SELECT assignment_id FROM VOLUNTEER_ASSIGNMENT
                       WHERE location_id=%s AND assignment_date=%s AND time_slot=%s AND status='active' LIMIT 1""",
                    (demo_location_id, demo_date, demo_time_slot),
                )
                any_location_slot = cursor.fetchone()
                cursor.execute(
                    """SELECT assignment_id FROM VOLUNTEER_ASSIGNMENT
                       WHERE volunteer_id=%s AND assignment_date=%s AND time_slot=%s AND status='active' LIMIT 1""",
                    (volunteer_ids[0], demo_date, demo_time_slot),
                )
                volunteer_conflict = cursor.fetchone()
                if not any_location_slot and not volunteer_conflict:
                    cursor.execute(
                        """INSERT INTO VOLUNTEER_ASSIGNMENT
                           (volunteer_id,location_id,assignment_date,time_slot,status,assigned_by_user_id)
                           VALUES (%s,%s,%s,%s,'active',%s)""",
                        (volunteer_ids[0],demo_location_id,demo_date,demo_time_slot,admin_user_id),
                    )
                    demo_assignment_id = cursor.lastrowid

        if allocation_id and demo_location_id and demo_listing_active:
            cursor.execute("SELECT allocated_quantity FROM ALLOCATION WHERE allocation_id=%s", (allocation_id,))
            allocated_row = cursor.fetchone()
            cursor.execute("SELECT COALESCE(SUM(collected_quantity),0) FROM PICKUP WHERE allocation_id=%s AND status='successful'", (allocation_id,))
            collected_row = cursor.fetchone()
            remaining_demo = Decimal(str(allocated_row[0])) - Decimal(str(collected_row[0])) if allocated_row else Decimal("0")
            cursor.execute("SELECT pickup_id FROM PICKUP WHERE allocation_id=%s AND status='scheduled' LIMIT 1", (allocation_id,))
            scheduled_demo = cursor.fetchone()
            if remaining_demo > 0 and not scheduled_demo:
                scheduled_at = datetime.combine(demo_date, time(9, 0))
                if demo_assignment_id:
                    cursor.execute(
                        """INSERT INTO PICKUP(allocation_id,location_id,assignment_id,scheduled_at,status,collected_quantity)
                           VALUES(%s,%s,%s,%s,'scheduled',0)""",
                        (allocation_id,demo_location_id,demo_assignment_id,scheduled_at),
                    )
                else:
                    cursor.execute(
                        """INSERT INTO PICKUP(allocation_id,location_id,driver_name,driver_contact,scheduled_at,status,collected_quantity)
                           VALUES(%s,%s,'Demo Driver','01700000099',%s,'scheduled',0)""",
                        (allocation_id,demo_location_id,scheduled_at),
                    )

        connection.commit()
        print("Demo data is ready.")
        print("Administrator: admin@foodbridge.local / Admin@12345")
        print("Donor:         donor@foodbridge.local / Donor@12345")
        print("Recipient:     recipient@foodbridge.local / Recipient@12345")
        print("Sample approved volunteers, locations, food listing, allocation, assignment, pickup and money pledge were added or reused.")
        print("The sample pickup is scheduled for the next Tuesday morning, if the allocation still has food remaining.")
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


if __name__ == "__main__":
    main()
