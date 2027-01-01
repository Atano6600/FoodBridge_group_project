USE food_donation_db;

-- Run this migration ONCE if you already have the previous FoodBridge database.
-- If this is a brand-new database, import schema.sql instead and do not run this file.

-- Distinguish non-charity/non-shelter recipient organizations from donor "other" organizations.
ALTER TABLE ORGANIZATION
    MODIFY COLUMN organization_type ENUM('restaurant','cafeteria','charity','shelter','other','recipient_other') NOT NULL DEFAULT 'other';

-- Add pickup fields only if they are not already present. This also avoids a
-- duplicate-column error if a previous partial migration added one of them.
SET @has_arrived_at = (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='PICKUP' AND COLUMN_NAME='arrived_at'
);
SET @sql_arrived_at = IF(@has_arrived_at=0,
    'ALTER TABLE PICKUP ADD COLUMN arrived_at DATETIME NULL AFTER scheduled_at',
    'SELECT 1'
);
PREPARE stmt_arrived_at FROM @sql_arrived_at;
EXECUTE stmt_arrived_at;
DEALLOCATE PREPARE stmt_arrived_at;

SET @has_driver_name = (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='PICKUP' AND COLUMN_NAME='driver_name'
);
SET @sql_driver_name = IF(@has_driver_name=0,
    'ALTER TABLE PICKUP ADD COLUMN driver_name VARCHAR(120) NULL AFTER completed_at',
    'SELECT 1'
);
PREPARE stmt_driver_name FROM @sql_driver_name;
EXECUTE stmt_driver_name;
DEALLOCATE PREPARE stmt_driver_name;

SET @has_driver_contact = (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='PICKUP' AND COLUMN_NAME='driver_contact'
);
SET @sql_driver_contact = IF(@has_driver_contact=0,
    'ALTER TABLE PICKUP ADD COLUMN driver_contact VARCHAR(30) NULL AFTER driver_name',
    'SELECT 1'
);
PREPARE stmt_driver_contact FROM @sql_driver_contact;
EXECUTE stmt_driver_contact;
DEALLOCATE PREPARE stmt_driver_contact;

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
