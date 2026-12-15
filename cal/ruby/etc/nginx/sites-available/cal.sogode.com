# cal.sogode.com on ruby: bookings, from the cal.diy stack in /opt/cal. Managed
# in homelab/cal/ruby; installed by infra/ansible/outside.yml.
#
# THE INTERNET GETS THE BOOKING PAGES, NOT THE APPLICATION. Login, settings and
# the rest of the API are for home and VPN ranges. This is a list of what is
# open, never of what is closed: the app serves every page under a language
# prefix too (/fr/auth/login), so blocking paths one by one would miss some.
#
# peet, in the first public location, is the owner's username in cal.diy.

# An encoded slash or dot lets nginx and the app read one path as two different
# ones. Only the path counts: query strings carry encoded slashes all the time.
map $request_uri $cal_odd_path {
    default                                             0;
    "~*^[^?]*(%2f|%5c|%2e|%25|//|/\.\.?(/|\?|$))"       1;
}

# Empty for everything but the calls that send mail or write to the calendar,
# and an empty key is not counted.
map "$request_method $uri" $cal_write_key {
    default "";
    "~^POST /api/(book|cancel|verify-booking-token|trpc/auth)"  $binary_remote_addr;
}

limit_req_zone $cal_write_key      zone=cal_write:1m rate=6r/m;
limit_req_zone $binary_remote_addr zone=cal_app:10m  rate=10r/s;

server {
    listen 80;
    listen [::]:80;
    server_name cal.sogode.com;

    access_log /var/log/nginx/cal.sogode.com.access.log;
    error_log  /var/log/nginx/cal.sogode.com.error.log;

    location / {
        return 308 https://cal.sogode.com$request_uri;
    }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name cal.sogode.com;

    ssl_certificate     /etc/letsencrypt/live/cal.sogode.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/cal.sogode.com/privkey.pem;

    access_log /var/log/nginx/cal.sogode.com.access.log;
    error_log  /var/log/nginx/cal.sogode.com.error.log;

    server_tokens off;
    add_header Strict-Transport-Security "max-age=63072000" always;
    # The booking calendar is embedded in sogode.com, and nowhere else.
    add_header Content-Security-Policy "frame-ancestors 'self' https://sogode.com https://www.sogode.com" always;

    client_max_body_size 5m;

    if ($cal_odd_path) { return 400; }

    proxy_http_version 1.1;
    proxy_set_header Host              $host;
    proxy_set_header Connection        "";
    proxy_set_header X-Forwarded-Host  $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For   $remote_addr;
    proxy_set_header X-Real-IP         $remote_addr;
    # The app takes a client's address from these two before any other, and
    # limits bookings by it. Here only a client could have sent them.
    proxy_set_header CF-Connecting-IP  "";
    proxy_set_header True-Client-IP    "";
    proxy_hide_header X-Powered-By;
    proxy_connect_timeout 5s;
    proxy_read_timeout    60s;
    proxy_buffers 16 16k;
    proxy_buffer_size 32k;

    # Public: the owner's booking pages, and a customer's own booking by its
    # unguessable id, to look at, move or cancel.
    location ~ ^/(peet(/[\w-]+)?(/embed)?|d/[\w-]+/[\w-]+|(booking|booking-successful|reschedule|cancel)/[\w-]+(/embed)?)$ {
        limit_except GET { deny all; }
        limit_req zone=cal_app burst=40 nodelay;
        proxy_pass http://127.0.0.1:19083;
    }

    # Public: what those pages load.
    location ~ ^/(_next/static|embed|icons|fonts|emails|app-store|country-flag-icons|api/avatar)/ {
        limit_except GET { deny all; }
        proxy_pass http://127.0.0.1:19083;
    }
    location ~ ^/(embed\.js|favicon\.ico|site\.webmanifest|robots\.txt|avatar\.svg|[\w-]+\.(png|svg|ttf)|api/(csrf|geolocation|auth/session|social/og/image))$ {
        limit_except GET { deny all; }
        proxy_pass http://127.0.0.1:19083;
    }

    # The page's icon. The app would fetch its own from its public name, which
    # does not answer from inside its container.
    location = /api/logo {
        return 302 https://sogode.com/wp-content/uploads/2025/11/cropped-sogode-logo-192x192.png;
    }

    # Public: the calls those pages make. The read-only ones are free slots,
    # time zones and translations; a slot is held while the form is filled in.
    location ~ ^/api/(trpc/(public|slots|timezones|i18n|features)/[\w.,]+|trpc/auth/(sendVerifyEmailCode|verifyCodeUnAuthenticated)|book/(event|recurring-event)|cancel)$ {
        limit_req zone=cal_write burst=5 nodelay;
        limit_req zone=cal_app   burst=40 nodelay;
        proxy_pass http://127.0.0.1:19083;
    }

    # Public: the accept and reject links in the owner's mail. Each carries a
    # token for one booking.
    location ~ ^/api/(link|verify-booking-token)/?$ {
        limit_req zone=cal_write burst=5 nodelay;
        limit_req zone=cal_app   burst=10 nodelay;
        proxy_pass http://127.0.0.1:19083;
    }

    # Everything else: the owner's side, and the first-run page that makes the
    # administrator for whoever opens it first.
    location / {
        include snippets/home-lan-allow.conf;
        deny all;
        proxy_pass http://127.0.0.1:19083;
    }
}
