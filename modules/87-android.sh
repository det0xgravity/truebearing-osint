# shellcheck shell=bash
# android — an Android phone on the workstation, for apps that only exist on
# mobile (messaging, social and marketplace apps) used with research accounts.
# Linux: Waydroid, LineageOS in a container that shares this machine's kernel,
# so it needs no KVM and works in VMs and on arm64. Opt-in (about 1 GB to
# download): ./install.sh --only android, or tb-update --only android.
# Driven from tb-android.

tb_register android "Android phone (Waydroid) for mobile apps, opt-in: about 1 GB" "linux optin" mod_android

TB_ANDROID_APT=""          # extra apt-get arguments (Debian 13: -t trixie-backports)

# Where waydroid comes from: the distribution when it has it, Debian 13's
# backports, or the Waydroid project's own repository for Ubuntu releases
# that lack it (https://docs.waydro.id/usage/install-on-desktops).
tb_android_source() {
  local codename=""
  # shellcheck disable=SC1091
  codename=$(. /etc/os-release && printf '%s' "${VERSION_CODENAME:-}")
  if [ "$TB_PLATFORM:$codename" = debian:trixie ]; then
    if ! grep -rqs 'trixie-backports' /etc/apt/sources.list /etc/apt/sources.list.d/; then
      sudo tee /etc/apt/sources.list.d/truebearing-backports.sources >/dev/null <<'EOF' || return 1
# Debian 13 backports, added by True Bearing OSINT for Waydroid
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
      # shellcheck disable=SC2034  # read by tb_apt_update in lib/common.sh
      TB_APT_UPDATED=0
    fi
    TB_ANDROID_APT="-t trixie-backports"
    return 0
  fi
  tb_apt_update || return 1
  apt-cache show waydroid >/dev/null 2>&1 && return 0
  case "$TB_PLATFORM:$codename" in
    ubuntu:jammy|ubuntu:noble|ubuntu:plucky|ubuntu:questing)
      [ -f /etc/apt/sources.list.d/waydroid.list ] && return 0
      sudo curl -fsSLo /usr/share/keyrings/waydroid.gpg https://repo.waydro.id/waydroid.gpg || return 1
      echo "deb [signed-by=/usr/share/keyrings/waydroid.gpg] https://repo.waydro.id/ $codename main" \
        | sudo tee /etc/apt/sources.list.d/waydroid.list >/dev/null
      # shellcheck disable=SC2034
      TB_APT_UPDATED=0 ;;
    *)
      tb_warn "Waydroid isn't packaged for $TB_PLATFORM ${codename:-?}; see https://docs.waydro.id/usage/install-on-desktops"
      return 1 ;;
  esac
}

# Android needs three binder devices. Kernels with binderfs (Ubuntu) create
# them on demand; Debian's binder_linux module makes only "binder" unless told
# otherwise, so it's loaded at boot with all three.
tb_android_binder() {
  local cfg devs=binder,hwbinder,vndbinder
  cfg="/boot/config-$(uname -r)"
  if ! sudo modinfo binder_linux >/dev/null 2>&1; then
    if [ -f "$cfg" ] && grep -q '^CONFIG_ANDROID_BINDER_IPC=y' "$cfg"; then return 0; fi
    tb_warn "This kernel has no Android binder driver, which Waydroid needs (kernel $(uname -r))"
    return 1
  fi
  printf '%s\n' binder_linux | sudo tee /etc/modules-load.d/truebearing-android.conf >/dev/null
  if [ -f "$cfg" ] && grep -q '^CONFIG_ANDROID_BINDERFS=y' "$cfg"; then
    grep -q '^binder_linux ' /proc/modules || sudo modprobe binder_linux
    return 0
  fi
  printf 'options binder_linux devices=%s\n' "$devs" | sudo tee /etc/modprobe.d/truebearing-android.conf >/dev/null
  if [ ! -e /dev/hwbinder ] || [ ! -e /dev/vndbinder ]; then
    # loaded earlier with only /dev/binder: reload it (nothing uses it yet)
    grep -q '^binder_linux ' /proc/modules && sudo modprobe -r binder_linux 2>/dev/null
    sudo modprobe binder_linux devices="$devs" || return 1
  fi
  [ -e /dev/hwbinder ] && [ -e /dev/vndbinder ] \
    || { tb_warn "The binder devices didn't appear (/dev/hwbinder, /dev/vndbinder); a reboot may help"; return 1; }
}

# Software rendering in a VM without 3D acceleration (UTM's default display,
# VirtualBox, VMware): Android's own GPU drivers would show a black screen.
# https://docs.waydro.id/faq/get-waydroid-to-work-through-a-vm
tb_android_render() {
  local cfg=/var/lib/waydroid/waydroid.cfg virt="" renderer=""
  [ -f "$cfg" ] || return 0
  tb_has systemd-detect-virt && virt=$(systemd-detect-virt --vm 2>/dev/null)
  { [ -z "$virt" ] || [ "$virt" = none ]; } && return 0
  tb_has glxinfo && renderer=$(glxinfo -B 2>/dev/null | sed -n 's/.*OpenGL renderer string: //p')
  case "$renderer" in
    ""|*llvmpipe*|*softpipe*|*SVGA3D*) ;;
    *) tb_info "3D acceleration in this VM ($renderer): Android uses it"; return 0 ;;
  esac
  sudo python3 - "$cfg" <<'PY'
import configparser, sys
path = sys.argv[1]
cfg = configparser.ConfigParser()
cfg.optionxform = str
cfg.read(path)
if not cfg.has_section("properties"):
    cfg.add_section("properties")
want = {"ro.hardware.gralloc": "default", "ro.hardware.egl": "swiftshader"}
if all(cfg.get("properties", k, fallback=None) == v for k, v in want.items()):
    sys.exit(0)
for k, v in want.items():
    cfg.set("properties", k, v)
with open(path, "w") as f:
    cfg.write(f)
sys.exit(3)
PY
  case $? in
    0) return 0 ;;
    3) sudo waydroid upgrade -o >/dev/null 2>&1
       tb_info "No 3D acceleration in this VM: Android set to software rendering (slower, but it shows)" ;;
    *) tb_warn "Couldn't set software rendering in $cfg"; return 1 ;;
  esac
}

mod_android() {
  tb_android_source || return 1
  tb_apt_update || return 1
  # shellcheck disable=SC2086  # TB_ANDROID_APT is empty or "-t <suite>"
  tb_bg "${TB_LOG:-/dev/null}" "apt: waydroid" sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q $TB_ANDROID_APT waydroid \
    || { tb_warn "Waydroid couldn't be installed"; return 1; }
  # adb: screenshots and files for tb-android; weston: shows Android on X11
  # desktops (XFCE, MATE, Kasm), which Waydroid can't use directly;
  # mesa-utils: glxinfo, to tell whether this VM has 3D acceleration
  tb_apt adb weston mesa-utils || tb_warn "Some Android helpers didn't install (tb-android does less without them)"
  tb_android_binder || return 1
  if [ ! -f /var/lib/waydroid/waydroid.cfg ]; then
    tb_bg "${TB_LOG:-/dev/null}" "Waydroid: downloading Android (about 1 GB)" sudo waydroid init \
      || { tb_warn "The Android image didn't download: sudo waydroid init"; return 1; }
    tb_info "Android (LineageOS, no Google apps) installed: open it from tb-android"
  elif [ "${TB_UPDATE:-0}" = 1 ]; then
    if waydroid status 2>/dev/null | grep -q '^Session:.*RUNNING'; then
      tb_info "Android is open: its system update is left for next time"
    else
      tb_bg "${TB_LOG:-/dev/null}" "Waydroid: Android system update" sudo waydroid upgrade \
        || tb_warn "The Android system update failed: sudo waydroid upgrade"
    fi
  fi
  tb_android_render
  # start it if it isn't running (a restart would close an open Android)
  sudo systemctl enable --now waydroid-container >/dev/null 2>&1 \
    || tb_warn "The Waydroid container service didn't start: systemctl status waydroid-container"
  # LAN isolation, if on, gains its rules for the Android bridge (waydroid0)
  [ -f /etc/truebearing/lan-block.nft ] && { TB_LAN_NOAUDIT=1 "$TB_BIN/tb-lan" on >/dev/null || tb_warn "LAN isolation rules weren't refreshed: tb-lan on"; }
  return 0
}
