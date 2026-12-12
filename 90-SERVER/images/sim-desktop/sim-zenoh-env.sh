# Sourced by the desktop (/etc/entrypoint.sh) and by the Zenoh router (sim-zenohd).
# With SIM_ZENOH_USER / SIM_ZENOH_PASSWORD set, every Zenoh connection must log in. The nodes of
# the session also connect directly to each other, so they all need the list of valid users, not
# only the router: without it they reject each other and only see the topics from outside.
if [ -n "$SIM_ZENOH_USER" ] && [ -n "$SIM_ZENOH_PASSWORD" ]; then
  # written apart and moved: the desktop and the router may do this at the same time
  (umask 077; printf '%s:%s\n' "$SIM_ZENOH_USER" "$SIM_ZENOH_PASSWORD" > "/tmp/zenoh-users.$$" && mv -f "/tmp/zenoh-users.$$" /tmp/zenoh-users)
  export ZENOH_CONFIG_OVERRIDE="${ZENOH_CONFIG_OVERRIDE:+$ZENOH_CONFIG_OVERRIDE;}transport/auth/usrpwd/dictionary_file=\"/tmp/zenoh-users\""
fi
