# ruby's own pages: PostfixAdmin, rspamd and the reports, for the home networks
# and the VPN. Managed in homelab/postfixadmin/ruby; installed by
# infra/ansible/outside.yml.

# Set the `immutable` cache control options only for assets with a cache busting `v` argument
map $arg_v $asset_immutable {
	"" "";
	default "immutable";
}

server {
	listen 80;
	listen [::]:80;

	server_name ruby.peetvandesande.com;
	access_log /var/log/nginx/ruby.peetvandesande.com-http-access.log;
	error_log  /var/log/nginx/ruby.peetvandesande.com-http-error.log;

	location /.well-known/acme-challenge/ {
		alias /var/www/letsencrypt/$server_name/acme-challenge/;
	}

	location = /nginx_status {
        	stub_status;
		include snippets/home-lan-allow.conf;
        	deny all;
        }

	location / {
		return 301 https://$server_name$request_uri;
	}
}

server {
	# SSL configuration
	#
	listen 443 ssl;
	listen [::]:443 ssl;
	http2 on;

	server_name ruby.peetvandesande.com;
	access_log /var/log/nginx/ruby.peetvandesande.com-https-access.log;
	error_log  /var/log/nginx/ruby.peetvandesande.com-https-error.log;

    ssl_certificate /etc/letsencrypt/live/peetvandesande.com/fullchain.pem; # managed by Certbot
    ssl_certificate_key /etc/letsencrypt/live/peetvandesande.com/privkey.pem; # managed by Certbot
	ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;		# managed by Certbot

# 	ssl_session_timeout 1d;
# 	ssl_session_cache shared:MozSSL:10m;
# 	ssl_session_tickets off;
# 
# 	# modern configuration
# 	ssl_protocols TLSv1.3;
#	ssl_prefer_server_ciphers off;
	
	# HSTS (ngx_http_headers_module is required) (63072000 seconds)
	add_header Strict-Transport-Security "max-age=63072000" always;

	# Add further security headers
	add_header X-Content-Type-Options "nosniff";
	add_header X-Frame-Options "SAMEORIGIN";
	add_header Referrer-Policy "no-referrer";
	
	# # Disable for now as not supported by Let's Encrypt
	# # OCSP stapling
	# ssl_stapling on;
	# ssl_stapling_verify on;
	
	# verify chain of trust of OCSP response using Root CA and Intermediate certs
	#ssl_trusted_certificate /path/to/root_CA_cert_plus_intermediates;
	
	# replace with the IP address of your resolver
	#resolver 127.0.0.1;

	client_max_body_size 512M;
	client_body_timeout 300s;

	# The settings allows you to optimize the HTTP2 bandwidth.
	# See https://blog.cloudflare.com/delivering-http-2-upload-speed-improvements/
	# for tuning hints
	client_body_buffer_size 512k;

	location / {
		root /var/www/html;
		index index.html;
## 		allow 172.31.1.0/24;
## 		allow 192.168.0.0/16;
## # 		# Too funky for now, needs home reverse proxy set up first
## # 		# Redirect home traffic instead of proxying
## # 		if ($home_ip) {
## # 			return 301 https://nextcloud.lan;
## # 		}
## 		proxy_set_header Host              $host;	# keep original ruby.peetvandesande.com
## 		proxy_set_header X-Real-IP         $remote_addr;
## 		proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
## 		proxy_set_header X-Forwarded-Proto $scheme;
## 		proxy_set_header X-Forwarded-Host  $host;
## 		proxy_set_header X-Forwarded-Port  $server_port;
## 		proxy_pass https://nextcloud.lan;
## 
## 		# Performance tweaks
## 		proxy_read_timeout      3600s;
## 		proxy_send_timeout      3600s;
## 		proxy_connect_timeout   60s;
## 		proxy_buffering         off;
	}

	location ~ /\.ht {
		deny all;
	}

	location /nginx_status {
        	stub_status;
		include snippets/home-lan-allow.conf;
        	deny all;
        }

	location /reports {
		alias /var/www/goaccess;
		include snippets/home-lan-allow.conf;
        	deny all;
		autoindex on;
	}

	# PostfixAdmin, in Docker: /opt/postfixadmin. These two pages change the
	# database's tables, which schema.sh there does instead.
	location ~ ^/postfixadmin/(setup|upgrade)\.php { return 404; }

	location = /postfixadmin {
		return 301 /postfixadmin/;
	}

	location /postfixadmin/ {
		include snippets/home-lan-allow.conf;
        	deny all;

		proxy_pass http://127.0.0.1:19082/;
		proxy_set_header Host $host;
		proxy_set_header X-Real-IP $remote_addr;
		proxy_set_header X-Forwarded-Proto $scheme;

		# PostfixAdmin sends its own, stricter X-Frame-Options, and a header
		# set here replaces all of the server's.
		add_header Strict-Transport-Security "max-age=63072000" always;
		add_header X-Content-Type-Options "nosniff";
		add_header Referrer-Policy "no-referrer";
	}

	location /irri {
		allow all;
		alias /var/www/irri;
	}

	location /rspamd/ {
		include snippets/home-lan-allow.conf;
        	deny all;

		#proxy_pass http://localhost:11334/;
		proxy_pass http://unix:/run/rspamd/controller.sock:/;
		proxy_set_header Host $host;
		proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
		proxy_set_header X-Real-IP $remote_addr;
		proxy_set_header X-Forwarded-Proto $scheme;
		proxy_buffering off;
	}
}
