-- FoodBridge - Updated CSE370 schema for all nine project features
-- MySQL relational schema. Run this file in phpMyAdmin (Import or SQL tab).
-- The USER entity from the supplied ER diagram is named `USER` and quoted
-- because USER is also a MySQL function name.

CREATE DATABASE IF NOT EXISTS food_donation_db
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE food_donation_db;

CREATE TABLE IF NOT EXISTS ORGANIZATION (
    organization_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    organization_type ENUM('restaurant', 'cafeteria', 'charity', 'shelter', 'other', 'recipient_other') NOT NULL DEFAULT 'other',
    email VARCHAR(150) NOT NULL UNIQUE,
    phone VARCHAR(30),
    address VARCHAR(255),
    contact_person VARCHAR(120) NOT NULL,
    verification_status ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',
    account_status ENUM('active', 'inactive') NOT NULL DEFAULT 'active',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS `USER` (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    organization_id INT NULL,
    name VARCHAR(120) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('admin', 'donor', 'recipient', 'volunteer') NOT NULL DEFAULT 'donor',
    status ENUM('active', 'inactive') NOT NULL DEFAULT 'active',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_user_organization FOREIGN KEY (organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX idx_user_organization (organization_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS VOLUNTEER (
    volunteer_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    phone VARCHAR(30),
    address VARCHAR(255),
    working_hour VARCHAR(100),
    available_days VARCHAR(150),
    volunteer_status ENUM('pending', 'approved', 'inactive') NOT NULL DEFAULT 'pending',
    CONSTRAINT fk_volunteer_user FOREIGN KEY (user_id)
        REFERENCES `USER`(user_id) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS VOLUNTEER_SKILLS (
    volunteer_id INT NOT NULL,
    skill VARCHAR(100) NOT NULL,
    PRIMARY KEY (volunteer_id, skill),
    CONSTRAINT fk_skill_volunteer FOREIGN KEY (volunteer_id)
        REFERENCES VOLUNTEER(volunteer_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS LOCATION (
    location_id INT AUTO_INCREMENT PRIMARY KEY,
    location_name VARCHAR(150) NOT NULL,
    full_address VARCHAR(255) NOT NULL,
    area VARCHAR(100),
    latitude DECIMAL(10, 7),
    longitude DECIMAL(10, 7),
    contact_info VARCHAR(150),
    operating_hours VARCHAR(120),
    status ENUM('available', 'occupied', 'closed') NOT NULL DEFAULT 'available'
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS FOOD_CATEGORY (
    category_id INT AUTO_INCREMENT PRIMARY KEY,
    category_name VARCHAR(100) NOT NULL UNIQUE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS FOOD_LISTING (
    listing_id INT AUTO_INCREMENT PRIMARY KEY,
    organization_id INT NOT NULL,
    category_id INT NOT NULL,
    food_name VARCHAR(150) NOT NULL,
    description TEXT,
    quantity_total DECIMAL(10, 2) NOT NULL,
    quantity_available DECIMAL(10, 2) NOT NULL,
    unit VARCHAR(40) NOT NULL,
    prepared_at DATETIME NULL,
    expiry_at DATETIME NULL,
    pickup_start DATETIME NULL,
    pickup_end DATETIME NULL,
    status ENUM('available', 'reserved', 'expired', 'inactive') NOT NULL DEFAULT 'available',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_listing_organization FOREIGN KEY (organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_listing_category FOREIGN KEY (category_id)
        REFERENCES FOOD_CATEGORY(category_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    INDEX idx_listing_organization (organization_id),
    INDEX idx_listing_category (category_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS VOLUNTEER_ASSIGNMENT (
    assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    volunteer_id INT NOT NULL,
    organization_id INT NULL,
    location_id INT NOT NULL,
    assignment_date DATE NOT NULL,
    time_slot VARCHAR(50) NOT NULL,
    status ENUM('active', 'completed', 'cancelled') NOT NULL DEFAULT 'active',
    assigned_by_user_id INT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Only active assignments generate a key. MySQL allows multiple NULL values
    -- in a UNIQUE index, so cancelled/completed historical rows remain available.
    active_slot_key VARCHAR(191) GENERATED ALWAYS AS (
        CASE WHEN status = 'active'
        THEN CONCAT(location_id, '|', assignment_date, '|', time_slot)
        ELSE NULL END
    ) STORED,
    CONSTRAINT fk_assignment_volunteer FOREIGN KEY (volunteer_id)
        REFERENCES VOLUNTEER(volunteer_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_assignment_organization FOREIGN KEY (organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE SET NULL ON UPDATE CASCADE,
    CONSTRAINT fk_assignment_location FOREIGN KEY (location_id)
        REFERENCES LOCATION(location_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_assignment_admin FOREIGN KEY (assigned_by_user_id)
        REFERENCES `USER`(user_id) ON DELETE SET NULL ON UPDATE CASCADE,
    UNIQUE KEY uq_one_active_volunteer_per_location_slot (active_slot_key),
    INDEX idx_assignment_date (assignment_date),
    INDEX idx_assignment_volunteer (volunteer_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS DONATION_REQUEST (
    request_id INT AUTO_INCREMENT PRIMARY KEY,
    listing_id INT NOT NULL,
    recipient_organization_id INT NULL,
    requested_quantity DECIMAL(10, 2) NOT NULL,
    status ENUM('pending', 'approved', 'rejected', 'cancelled') NOT NULL DEFAULT 'pending',
    submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at DATETIME NULL,
    CONSTRAINT fk_request_listing FOREIGN KEY (listing_id)
        REFERENCES FOOD_LISTING(listing_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_request_recipient FOREIGN KEY (recipient_organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE SET NULL ON UPDATE CASCADE,
    INDEX idx_request_listing (listing_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS ALLOCATION (
    allocation_id INT AUTO_INCREMENT PRIMARY KEY,
    request_id INT NOT NULL UNIQUE,
    allocated_quantity DECIMAL(10, 2) NOT NULL,
    allocated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_allocation_request FOREIGN KEY (request_id)
        REFERENCES DONATION_REQUEST(request_id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

-- Feature 3 manages the scheduled fields (allocation, location, assignment/driver,
-- scheduled_at). Feature 8 fills arrival_at, completed_at, status and
-- collected_quantity. Feature 9 reads finalized successful/unsuccessful rows.
-- These features intentionally share this one PICKUP table; no duplicate table
-- is required because they are stages of the same collection record.
CREATE TABLE IF NOT EXISTS PICKUP (
    pickup_id INT AUTO_INCREMENT PRIMARY KEY,
    allocation_id INT NOT NULL,
    location_id INT NOT NULL,
    assignment_id INT NULL,
    scheduled_at DATETIME NOT NULL,
    arrived_at DATETIME NULL,
    completed_at DATETIME NULL,
    driver_name VARCHAR(120) NULL,
    driver_contact VARCHAR(30) NULL,
    collected_quantity DECIMAL(10, 2) NOT NULL DEFAULT 0,
    status ENUM('scheduled', 'successful', 'unsuccessful', 'cancelled') NOT NULL DEFAULT 'scheduled',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_pickup_allocation FOREIGN KEY (allocation_id)
        REFERENCES ALLOCATION(allocation_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_pickup_location FOREIGN KEY (location_id)
        REFERENCES LOCATION(location_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_pickup_assignment FOREIGN KEY (assignment_id)
        REFERENCES VOLUNTEER_ASSIGNMENT(assignment_id) ON DELETE SET NULL ON UPDATE CASCADE,
    INDEX idx_pickup_scheduled (scheduled_at),
    INDEX idx_pickup_status (status)
) ENGINE=InnoDB;



-- Feature 6: simple food requirements and donor money pledges.
-- A pledge is a recorded promise to contribute, not an online payment.
CREATE TABLE IF NOT EXISTS FOOD_REQUIREMENT (
    requirement_id INT AUTO_INCREMENT PRIMARY KEY,
    recipient_organization_id INT NOT NULL,
    assignment_id INT NULL,
    food_name VARCHAR(150) NOT NULL,
    quantity_needed DECIMAL(10, 2) NOT NULL,
    unit VARCHAR(40) NOT NULL,
    estimated_unit_cost_bdt DECIMAL(10, 2) NOT NULL,
    quantity_purchased DECIMAL(10, 2) NOT NULL DEFAULT 0,
    amount_spent_bdt DECIMAL(12, 2) NOT NULL DEFAULT 0,
    needed_by DATE NULL,
    status ENUM('open', 'funded', 'purchased', 'fulfilled', 'cancelled') NOT NULL DEFAULT 'open',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_requirement_recipient FOREIGN KEY (recipient_organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_requirement_assignment FOREIGN KEY (assignment_id)
        REFERENCES VOLUNTEER_ASSIGNMENT(assignment_id) ON DELETE SET NULL ON UPDATE CASCADE,
    INDEX idx_requirement_status (status),
    INDEX idx_requirement_recipient (recipient_organization_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS MONEY_DONATION (
    donation_id INT AUTO_INCREMENT PRIMARY KEY,
    requirement_id INT NOT NULL,
    donor_organization_id INT NOT NULL,
    pledge_amount_bdt DECIMAL(12, 2) NOT NULL,
    pledge_status ENUM('pledged', 'cancelled') NOT NULL DEFAULT 'pledged',
    pledged_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_money_requirement FOREIGN KEY (requirement_id)
        REFERENCES FOOD_REQUIREMENT(requirement_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_money_donor FOREIGN KEY (donor_organization_id)
        REFERENCES ORGANIZATION(organization_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    INDEX idx_money_requirement (requirement_id),
    INDEX idx_money_donor (donor_organization_id)
) ENGINE=InnoDB;
