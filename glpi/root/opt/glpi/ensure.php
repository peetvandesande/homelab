<?php
// Makes one thing true in GLPI and prints one line of JSON saying whether it had
// to change anything. Installed by infra/ansible/roles/glpi and run as www-data,
// never as root, by the role. It does only what GLPI's high-level API cannot:
//
//   oauth-client  an OAuth client by name, with grants, scopes and allowed
//                 addresses. The API needs one before it can be called at all,
//                 and a client can only be made in the UI or here.
//   profile       a profile by name and its rights, which the API does not expose.
//   user          which profile a user holds (that one alone, as the default),
//                 and which groups it belongs to; the API has neither.
//   entity        a setting of an entity (autoclose) that the API does not show.
//   impact        the impact relations between the objects the role manages (the
//                 API has no route for them), through ImpactRelation, which
//                 checks both ends exist and are of an enabled type.
//   api-client    a client of the classic API by name: the one IPv4 and the one
//                 IPv6 address it may call from (GLPI holds one of each for a
//                 client), and an app token of its own,
//                 which GLPI makes. With --active=0 it switches a client off
//                 instead, and makes none.
//
// It boots GLPI's own kernel, so every write goes through the same classes as
// the UI: secrets are stored encrypted with glpicrypt.key and caches are cleared.
//
//   php ensure.php oauth-client --name=N --grants=password --scopes=api
//       [--allowed-ips=A,B] [--rotate-secret]
//   php ensure.php profile --name=N --interface=central --rights=ticket=1,task=9
//   php ensure.php user --name=N [--profile=ID] [--groups=ID,ID]
//   php ensure.php entity --id=0 --set=autoclose_delay=7
//   php ensure.php api-client --name=N --addresses=IPV4,IPV6
//   php ensure.php api-client --name=N --active=0
//   php ensure.php impact < spec.json
//       spec: {"objects": [["Appliance", 1], ...], "relations": [["Appliance", 1, "Appliance", 2], ...]}
//       each relation is source, then impacted: the source's failure reaches the impacted item.
//
// Output: {"changed":bool, ...}. An OAuth client also gives "id" and
// "identifier", and "secret" only when it was just made or rotated: GLPI never
// shows a secret again, so the caller keeps it, and asks --rotate-secret for a
// new one if it lost the old. An active API client gives "app_token" every time:
// GLPI can read that one back.

if (PHP_SAPI !== 'cli') {
    exit(1);
}
// As bin/console does: a file made by root would be unwritable to php-fpm.
if (function_exists('posix_geteuid') && posix_geteuid() === 0) {
    fwrite(STDERR, "Run as www-data, not root.\n");
    exit(1);
}

$command = $argv[1] ?? '';
// getopt() stops at the sub-command, so read --name=value and --flag by hand.
$opts    = [];
foreach (array_slice($argv, 2) as $arg) {
    if (preg_match('/^--([a-z-]+)(?:=(.*))?$/s', $arg, $m)) {
        $opts[$m[1]] = $m[2] ?? true;
    }
}
$list    = static fn(?string $s): array => array_values(array_filter(array_map('trim', explode(',', (string) $s)), 'strlen'));
$need    = static function (string ...$names) use ($opts): void {
    foreach ($names as $n) {
        if (!isset($opts[$n]) || !is_string($opts[$n]) || $opts[$n] === '') {
            fwrite(STDERR, "Missing --$n.\n");
            exit(2);
        }
    }
};
$fail    = static function (string $msg): never {
    fwrite(STDERR, $msg . "\n");
    exit(1);
};

require_once '/opt/glpi/current/vendor/autoload.php';
$kernel = new \Glpi\Kernel\Kernel();
$kernel->boot();

$out = [];
switch ($command) {
    case 'oauth-client':
        $need('name', 'grants', 'scopes');
        $name   = $opts['name'];
        $grants = $list($opts['grants']);
        $scopes = $list($opts['scopes']);
        $ips    = implode(',', $list($opts['allowed-ips'] ?? ''));
        $bad    = array_diff($scopes, array_keys(\Glpi\OAuth\Server::getAllowedScopes()));
        if ($bad !== []) {
            $fail('Unknown scope: ' . implode(',', $bad));
        }
        $client = new OAuthClient();
        if (!$client->getFromDBByCrit(['name' => $name])) {
            // prepareInputForAdd makes the identifier and secret and encrypts the latter.
            $id = $client->add(['name' => $name, 'is_active' => 1, 'grants' => $grants,
                'scopes' => $scopes, 'allowed_ips' => $ips]);
            $id || $fail('Could not create the client.');
            // Read back: the secret is only ever in the database encrypted.
            $client->getFromDB($id);
            $out = ['changed' => true, 'secret' => (new GLPIKey())->decrypt($client->fields['secret'])];
            break;
        }
        $f       = $client->fields;
        $rotate  = array_key_exists('rotate-secret', $opts);
        $differs = !$f['is_active'] || array_values($f['grants']) != $grants
            || array_values($f['scopes']) != $scopes || (string) $f['allowed_ips'] !== $ips;
        $out = ['changed' => $differs || $rotate];
        if ($differs || $rotate) {
            // prepareInputForUpdate blanks redirect_uri unless it is passed back.
            $input = ['id' => $f['id'], 'is_active' => 1, 'grants' => $grants, 'scopes' => $scopes,
                'allowed_ips' => $ips, 'redirect_uri' => $f['redirect_uri']];
            if ($rotate) {
                $input['secret'] = $out['secret'] = OAuthClient::getNewIDOrSecret();
            }
            $client->update($input) || $fail('Could not update the client.');
        }
        break;

    case 'profile':
        $need('name', 'interface', 'rights');
        $wanted = [];
        foreach ($list($opts['rights']) as $pair) {
            [$right, $value] = array_pad(explode('=', $pair, 2), 2, '');
            ctype_digit($value) || $fail("Bad right: $pair");
            $wanted[$right] = (int) $value;
        }
        $profile = new Profile();
        $changed = false;
        if (!$profile->getFromDBByCrit(['name' => $opts['name']])) {
            // Profile::post_addItem gives the new profile a row for every right, at 0.
            $profile->add(['name' => $opts['name'], 'interface' => $opts['interface'], 'is_default' => 0])
                || $fail('Could not create the profile.');
            $changed = true;
        } elseif ($profile->fields['interface'] !== $opts['interface']) {
            $profile->update(['id' => $profile->getID(), 'interface' => $opts['interface']]) || $fail('Could not update the profile.');
            $changed = true;
        }
        // Every right the profile has, so one the list drops goes back to nothing.
        $have = array_column(iterator_to_array($DB->request(['FROM' => 'glpi_profilerights',
            'WHERE' => ['profiles_id' => $profile->getID()]])), 'rights', 'name');
        $set = [];
        foreach ($have as $right => $value) {
            if ((int) $value !== ($wanted[$right] ?? 0)) {
                $set[$right] = $wanted[$right] ?? 0;
            }
        }
        $unknown = array_diff(array_keys($wanted), array_keys($have));
        $unknown === [] || $fail('Unknown right: ' . implode(',', $unknown));
        if ($set !== []) {
            ProfileRight::updateProfileRights($profile->getID(), $set);
            $changed = true;
        }
        $out = ['id' => $profile->getID(), 'changed' => $changed];
        break;

    case 'user':
        $need('name');
        $user = new User();
        $user->getFromDBbyName($opts['name']) || $fail('No such user.');
        $changed = false;
        if (isset($opts['profile'])) {
            $profile_id = (int) $opts['profile'];
            // The profile the user holds, and no other: GLPI's rules also hand every new
            // account Self-Service, which would let it log in to the simple interface.
            $held   = iterator_to_array($DB->request(['FROM' => 'glpi_profiles_users', 'WHERE' => ['users_id' => $user->getID()]]));
            $keep   = null;
            foreach ($held as $row) {
                if ((int) $row['profiles_id'] === $profile_id && $keep === null) {
                    $keep = $row;
                }
            }
            $pu = new Profile_User();
            if ($keep === null) {
                $pu->add(['users_id' => $user->getID(), 'profiles_id' => $profile_id, 'entities_id' => 0, 'is_recursive' => 1])
                    || $fail('Could not grant the profile.');
                $changed = true;
            }
            foreach ($held as $row) {
                if ($keep === null || (int) $row['id'] !== (int) $keep['id']) {
                    $pu->delete(['id' => $row['id']]) || $fail('Could not remove a profile.');
                    $changed = true;
                }
            }
            if ((int) $user->fields['profiles_id'] !== $profile_id) {
                $user->update(['id' => $user->getID(), 'profiles_id' => $profile_id]) || $fail('Could not set the default profile.');
                $changed = true;
            }
        }
        $member = array_column(iterator_to_array($DB->request(['FROM' => 'glpi_groups_users',
            'WHERE' => ['users_id' => $user->getID()]])), 'groups_id');
        foreach ($list($opts['groups'] ?? '') as $group_id) {
            if (!in_array((int) $group_id, array_map('intval', $member), true)) {
                (new Group_User())->add(['users_id' => $user->getID(), 'groups_id' => (int) $group_id])
                    || $fail("Could not join group $group_id.");
                $changed = true;
            }
        }
        $out = ['id' => $user->getID(), 'changed' => $changed];
        break;

    case 'entity':
        $need('id', 'set');
        [$field, $value] = array_pad(explode('=', $opts['set'], 2), 2, '');
        $entity = new Entity();
        $entity->getFromDB((int) $opts['id']) || $fail('No such entity.');
        array_key_exists($field, $entity->fields) || $fail("Unknown field: $field");
        $changed = (string) $entity->fields[$field] !== $value;
        // Through Entity::update, which clears the cache that inherited values sit in.
        // It drops any field the session has no right to, and there is no session
        // here, so run as GLPI's own automatic actions do. Then read it back, since
        // a dropped field is not an error.
        if ($changed) {
            $_SESSION['glpicronuserrunning'] = 'ensure';
            $entity->update(['id' => $entity->getID(), $field => $value]) || $fail('Could not update the entity.');
            $entity->getFromDB($entity->getID());
            (string) $entity->fields[$field] === $value || $fail("$field was not changed.");
        }
        $out = ['changed' => $changed];
        break;

    case 'impact':
        // The role owns a relation only when both ends are in `objects`, so one a person
        // drew to or from anything else is left alone, and so is one the role drew that
        // has since lost an end from the list.
        $spec    = json_decode((string) stream_get_contents(STDIN), true);
        is_array($spec) && is_array($spec['objects'] ?? null) && is_array($spec['relations'] ?? null) || $fail('Bad spec.');
        $key     = static fn(string $type, int $id): string => $type . ':' . $id;
        $managed = [];
        foreach ($spec['objects'] as [$type, $id]) {
            $managed[$key($type, (int) $id)] = true;
        }
        $wanted = [];
        foreach ($spec['relations'] as [$st, $sid, $it, $iid]) {
            // The graph skips a type that is not enabled, so a relation on one would not show.
            foreach ([$st, $it] as $type) {
                Impact::isEnabled($type) || $fail("Impact analysis is not enabled for $type.");
            }
            $wanted[$key($st, (int) $sid) . '>' . $key($it, (int) $iid)] = [$st, (int) $sid, $it, (int) $iid];
        }
        $have = [];
        foreach ($DB->request(['FROM' => 'glpi_impactrelations']) as $row) {
            $src = $key($row['itemtype_source'], (int) $row['items_id_source']);
            $dst = $key($row['itemtype_impacted'], (int) $row['items_id_impacted']);
            if (isset($managed[$src], $managed[$dst])) {
                $have[$src . '>' . $dst] = (int) $row['id'];
            }
        }
        $added = $removed = 0;
        $relation = new ImpactRelation();
        foreach (array_diff_key($wanted, $have) as [$st, $sid, $it, $iid]) {
            $relation->add(['itemtype_source' => $st, 'items_id_source' => $sid, 'itemtype_impacted' => $it, 'items_id_impacted' => $iid])
                || $fail("Could not relate $st $sid to $it $iid.");
            $added++;
        }
        foreach (array_diff_key($have, $wanted) as $id) {
            $relation->delete(['id' => $id], true) || $fail("Could not remove relation $id.");
            $removed++;
        }
        $out = ['changed' => $added + $removed > 0, 'added' => $added, 'removed' => $removed];
        break;

    case 'api-client':
        $need('name');
        $client = new APIClient();
        $found  = $client->getFromDBByCrit(['name' => $opts['name']]);
        if (($opts['active'] ?? '1') === '0') {
            $changed = $found && (int) $client->fields['is_active'] === 1;
            if ($changed) {
                $client->update(['id' => $client->getID(), 'is_active' => 0]) || $fail('Could not switch the client off.');
            }
            $out = ['changed' => $changed];
            break;
        }
        $need('addresses');
        $v4 = array_values(array_filter($list($opts['addresses']), static fn($a) => filter_var($a, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false));
        $v6 = array_values(array_filter($list($opts['addresses']), static fn($a) => filter_var($a, FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) !== false));
        (count($v4) === 1 && count($v6) === 1 && count($list($opts['addresses'])) === 2) || $fail('Give one IPv4 and one IPv6 address.');
        $ipv4 = ip2long($v4[0]);
        // APIClient dates a new token from the session's clock, which a command-line run may not have.
        $_SESSION['glpi_currenttime'] ??= date('Y-m-d H:i:s');
        // GLPI compares the IPv6 address as text, so it is kept as nginx reports it: compressed, lower case.
        // Every call is written to GLPI's api.log.
        $input = ['name' => $opts['name'], 'is_active' => 1, 'ipv4_range_start' => $v4[0],
            'ipv4_range_end' => $v4[0], 'ipv6' => $v6[0], 'dolog_method' => APIClient::DOLOG_LOGS];
        if (!$found) {
            // prepareInputForAdd makes the token and encrypts it.
            $client->add($input + ['_reset_app_token' => 1]) || $fail('Could not create the client.');
            $changed = true;
        } else {
            $f       = $client->fields;
            $tokened = (string) $f['app_token'] !== '';
            $changed = !$tokened || !$f['is_active'] || (int) $f['ipv4_range_start'] !== $ipv4
                || (int) $f['ipv4_range_end'] !== $ipv4 || (string) $f['ipv6'] !== $v6[0]
                || (int) $f['dolog_method'] !== APIClient::DOLOG_LOGS;
            if ($changed) {
                $client->update(['id' => $f['id']] + $input + ($tokened ? [] : ['_reset_app_token' => 1]))
                    || $fail('Could not update the client.');
            }
        }
        $client->getFromDB($client->getID()) || $fail('The client cannot be read back.');
        $out = ['changed' => $changed, 'app_token' => (new GLPIKey())->decrypt($client->fields['app_token'])];
        break;

    default:
        $fail('Usage: ensure.php oauth-client|profile|user|entity|impact|api-client ...');
}

if ($command === 'oauth-client') {
    $out['id'] = (int) $client->getID();
    $out['identifier'] = $client->fields['identifier'];
}
echo json_encode($out), "\n";
