PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, salt BLOB, hash BLOB,
 profile TEXT NOT NULL, created REAL NOT NULL, version INTEGER NOT NULL DEFAULT 0, chat TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions(
 digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS restaurants(
 id TEXT PRIMARY KEY, name TEXT, city TEXT, cuisine TEXT, lat REAL, lng REAL, rating REAL,
 open_hours TEXT, is_open INTEGER, price_band INTEGER
);
CREATE TABLE IF NOT EXISTS dishes(
 id TEXT PRIMARY KEY, restaurant_id TEXT REFERENCES restaurants, name TEXT, veg_type TEXT, jain_friendly INTEGER,
 spice_level INTEGER, allergens TEXT, price INTEGER CHECK(price>0), prep_minutes INTEGER, rating REAL
);
CREATE INDEX IF NOT EXISTS menu_index ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS cart(
 user_id INTEGER REFERENCES users ON DELETE CASCADE, dish_id TEXT REFERENCES dishes, quantity INTEGER CHECK(quantity BETWEEN 1 AND 50),
 PRIMARY KEY(user_id,dish_id)
);
CREATE TABLE IF NOT EXISTS previews(
 user_id INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE, digest TEXT UNIQUE NOT NULL, snapshot TEXT NOT NULL,
 expires REAL NOT NULL, second INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders(
 id TEXT PRIMARY KEY, user_id INTEGER REFERENCES users ON DELETE CASCADE, created REAL, snapshot TEXT, cancelled INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS history ON orders(user_id,created DESC);
