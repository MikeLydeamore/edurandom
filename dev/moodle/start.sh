#!/bin/sh
# Download, install and seed a local Moodle on first start, then run Apache.
set -e
cd /var/www/html

if [ ! -f version.php ]; then
  echo "Downloading Moodle ($MOODLE_BRANCH)... this takes a minute."
  curl -fsSL "https://github.com/moodle/moodle/archive/refs/heads/$MOODLE_BRANCH.tar.gz" \
    | tar xz --strip-components=1 -C /var/www/html
fi

if [ ! -f config.php ]; then
  echo "Installing Moodle... this takes a few minutes."
  chown -R www-data:www-data /var/www/moodledata
  php admin/cli/install.php \
    --lang=en --wwwroot="$MOODLE_URL" --dataroot=/var/www/moodledata \
    --dbtype=pgsql --dbhost=moodle-db --dbname=moodle --dbuser=moodle --dbpass=moodle \
    --fullname="Local Moodle" --shortname=local --summary="edurandom test site" \
    --adminuser=admin --adminpass='Admin1234!' --adminemail=admin@example.com \
    --supportemail=admin@example.com --agree-license --non-interactive
  php /dev-moodle/seed.php
  chown -R www-data:www-data /var/www/moodledata
  chmod 644 config.php
  echo "Moodle is ready at $MOODLE_URL"
fi

exec moodle-docker-php-entrypoint apache2-foreground
