-- +goose Up
ALTER TABLE item_info ADD COLUMN platform_off_shelf INTEGER NOT NULL DEFAULT 0;
CREATE TABLE verified_item_copy_links (
    user_id BIGINT NOT NULL,
    source_account VARCHAR(80) NOT NULL,
    source_item VARCHAR(80) NOT NULL,
    target_account VARCHAR(80) NOT NULL,
    target_item VARCHAR(80) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, source_account, source_item, target_account),
    UNIQUE (user_id, target_account, target_item, source_account)
);

-- +goose Down
DROP TABLE verified_item_copy_links;
ALTER TABLE item_info DROP COLUMN platform_off_shelf;
