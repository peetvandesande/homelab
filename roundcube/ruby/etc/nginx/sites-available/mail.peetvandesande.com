# mail.peetvandesande.com on ruby: Roundcube, in the Docker stack of the
# roundcube repository. Managed in homelab/roundcube/ruby; installed by
# infra/ansible/outside.yml.
#
server {
    listen 80;
    listen [::]:80;
    server_name mail.peetvandesande.com;

    location /.well-known/acme-challenge/ {
        alias /var/www/letsencrypt/$server_name/acme-challenge/;
    }
    location / { return 301 https://$server_name$request_uri; }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;

    server_name mail.peetvandesande.com;
    access_log /var/log/nginx/mail.peetvandesande.com-https-access.log;
    error_log  /var/log/nginx/mail.peetvandesande.com-https-error.log warn;

    ssl_certificate /etc/letsencrypt/live/vps-5ca50660.vps.ovh.net/fullchain.pem; # managed by Certbot
    ssl_certificate_key /etc/letsencrypt/live/vps-5ca50660.vps.ovh.net/privkey.pem; # managed by Certbot
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem; # managed by Certbot

    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305;
    ssl_prefer_server_ciphers off;
    ssl_ecdh_curve X25519:prime256v1:secp384r1;
    ssl_session_cache shared:RCSSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    # ---- Fingerprinting ----
    server_tokens off;
    # more_clear_headers Server;   # requires nginx-extras

    # ---- Security headers ----
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains" always;
    add_header X-Content-Type-Options    "nosniff" always;
    add_header X-Frame-Options           "SAMEORIGIN" always;
    add_header X-Robots-Tag              "noindex, nofollow" always;
    add_header Referrer-Policy           "strict-origin-when-cross-origin" always;
    add_header Permissions-Policy        "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
    add_header Cross-Origin-Opener-Policy   "same-origin" always;
    add_header Cross-Origin-Resource-Policy "same-origin" always;

    # Start Report-Only, watch the console, then rename the header.
    add_header Content-Security-Policy-Report-Only "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' blob:; frame-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'" always;

    client_max_body_size 26m;
    client_body_timeout 30s;
    client_header_timeout 15s;
    send_timeout 30s;

    limit_conn rc_conn 24;

    # TEMP php2shell (CVE-2026-109618/9): webmail LAN/VPN-only until php8.4 is patched
    include snippets/home-lan-allow.conf;
    deny all;

    if ($request_method !~ ^(GET|HEAD|POST|OPTIONS)$) { return 405; }

    # The stack publishes on loopback only. It takes the client's address from
    # X-Real-IP, for its logs, its ip_check and fail2ban. Any X-Forwarded-For is
    # the client's own claim, so it is dropped.
    proxy_http_version 1.1;
    proxy_set_header Host            $host;
    proxy_set_header X-Real-IP       $remote_addr;
    proxy_set_header X-Forwarded-For "";
    proxy_set_header Connection      "";
    proxy_hide_header X-Powered-By;
    proxy_connect_timeout 5s;
    proxy_read_timeout 120s;
    proxy_buffers 16 16k;
    proxy_buffer_size 32k;

    # static.php serves only an allow-list of asset types and directories.
    location ^~ /static.php/ {
        limit_req zone=rc_app burst=60 nodelay;
        proxy_pass http://127.0.0.1:19081;
        expires 30d;
        add_header Cache-Control "public, immutable";
        add_header X-Content-Type-Options "nosniff" always;
    }

    location = /favicon.ico {
        proxy_pass http://127.0.0.1:19081/static.php/skins/elastic/images/favicon.ico;
        expires 30d;
        log_not_found off;
    }

    location / {
        limit_req zone=rc_login burst=4  nodelay;
        limit_req zone=rc_app   burst=40 nodelay;
        proxy_pass http://127.0.0.1:19081;
    }

    location ~ /\.    {
        deny all;
        log_not_found off;
    }

    error_page 429 = @toomany;
    location @toomany {
        default_type text/plain;
        return 429 "Too many requests. Try again shortly.\n";
    }
}
