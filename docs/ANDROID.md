# Android phone

Some services only exist as mobile apps, or show more in their app than on the
web: messaging apps, dating and marketplace apps, short-video apps. The
`android` module gives the workstation an Android phone for them, used with
research accounts, and `tb-android` brings what you see on it into the case.

On Linux the phone is [Waydroid](https://waydro.id): LineageOS (an open
Android build, without Google's apps) running in a container that shares the
machine's kernel. It needs no KVM, so it works inside a VM and on arm64. macOS
isn't covered yet.

## Installing

It's **opt-in**, because Android is about a 1 GB download. Normal installs and
updates leave it out until you ask for it:

```bash
tb-update --only android
```

From then on, `tb-update` keeps it up to date with everything else, including
Android's own system updates (skipped while Android is open).

The module:

- installs Waydroid from your distribution, from **Debian 13's backports** (added
  as `/etc/apt/sources.list.d/truebearing-backports.sources`), or from the
  Waydroid project's repository on Ubuntu releases that don't package it;
- loads the kernel's Android **binder** driver at every boot, with the three
  devices Android needs (`/etc/modules-load.d/truebearing-android.conf`, and on
  Debian `/etc/modprobe.d/truebearing-android.conf`);
- downloads Android (`sudo waydroid init`);
- in a VM without 3D acceleration, switches Android to software rendering
  (`ro.hardware.egl=swiftshader` in `/var/lib/waydroid/waydroid.cfg`), without
  which the screen stays black. It's slower but works;
- installs `adb` (screenshots and files), Weston (see below) and `glxinfo`.

| Machine | Works? |
|---|---|
| Debian 13, arm64 or x86_64, GNOME or XFCE | Yes |
| Ubuntu 24.04 and 26.04 | Yes (Waydroid's repository, or Ubuntu's own package) |
| Kali | Should work if Kali's repository carries Waydroid (it follows Debian testing, which does); untested |
| Parrot | Only if Parrot packages Waydroid; the module says so if not |
| Kasm | Should work, through Weston (below) |
| macOS | Not yet |

## Using it

**Android phone** in the main menu, or `tb-android`:

| Option (or command) | What it does |
|---|---|
| Open Android (`tb-android open`) | Starts Android in a window. The first start takes a minute or two |
| Install apps (`tb-android install FILE.apk…`) | Installs APK files; each one's SHA-256 is kept in the case (`android/apps_…/installed.sha256`) and the install is in the audit log |
| Screenshot to the case (`tb-android screenshot`) | A full-resolution screenshot from Android itself, with the phone's build and clock time (`device.txt`), sealed like every result |
| Copy files from the phone (`tb-android files`) | Copies Download, Pictures, DCIM, Movies and Documents into the case |
| Close Android (`tb-android stop`) | |
| Status (`tb-android status`) | Open or closed, its network address, whether LAN isolation covers it |
| Erase the phone (`tb-android reset`) | Deletes every app, account, login and file on the phone; Android itself stays. Use it between cases |

**X11 desktops** (XFCE, MATE, Kasm): Waydroid needs a Wayland desktop, which
these aren't. `tb-android` opens a small Wayland desktop, Weston, as a window
on yours, and shows Android inside it. Closing that window closes Android. The
window is 540×960 (a phone); set `TB_ANDROID_SIZE=720x1280` (width×height) to
change it. GNOME on Wayland shows Android directly.

## Getting apps

The phone has no Google Play. Ways to get apps, best first:

- **F-Droid** (open-source apps): download the F-Droid APK from
  [f-droid.org](https://f-droid.org) and install it with *Install apps*.
- **The app's own website**: many services publish their APK (Telegram, Signal,
  WhatsApp). Check the publisher's signature where they publish one.
- **Aurora Store** (from F-Droid) downloads apps from Google Play anonymously.
  That may break Google's terms of service; it's your decision.

Third-party APK mirrors repackage apps you can't verify: avoid them for a
machine that holds case data.

Apps that check whether the phone is a certified device (banking, some social
and dating apps, apps that use Google Play's *Play Integrity*) may refuse to
run or behave differently. Apps that need Google's services (push
notifications, Google sign-in) may not work.

## Tradecraft

- **One phone per case.** Erase the phone between cases so accounts, cookies and
  app data from one investigation never show up in another.
- **The phone shares the VM's internet connection**: its traffic leaves through
  the VM's VPN, if any. Check what you look like before signing in.
- **LAN isolation covers it.** When `tb-lan` is on, Android can't open
  connections to your local network either (its traffic is forwarded through
  the VM's `waydroid0` bridge, which the rules also filter).
- **Phone numbers.** Many apps need a number to register. Use one that belongs
  to the research identity, never your own.
- **Screenshots are evidence.** Take them with *Screenshot to the case*, not a
  desktop screenshot tool: they're full resolution, timestamped, hashed and in
  the audit log.

## Troubleshooting

**"This kernel has no Android binder driver"**: the running kernel lacks
`CONFIG_ANDROID_BINDER_IPC`. Debian's and Ubuntu's stock kernels have it; a
custom or cloud kernel may not. Check with
`grep -i binder /boot/config-$(uname -r)`.

**Black window**: the GPU drivers inside Android can't use your display. Rerun
`tb-update --only android`, which turns on software rendering in VMs, or set it
yourself (see [Waydroid's VM notes](https://docs.waydro.id/faq/get-waydroid-to-work-through-a-vm)).

**Android doesn't start**: `sudo systemctl status waydroid-container` and
`waydroid log` show why. After a kernel update, a reboot reloads the binder
driver.

**An app says it doesn't support this device**: many apps ship only ARM code.
On arm64 machines they run as they are; on x86_64 they need an ARM translation
layer, which True Bearing doesn't install (it isn't from an official source).

**Uninstalling**: `sudo apt purge waydroid`, then
`sudo rm -rf /var/lib/waydroid ~/.local/share/waydroid /etc/modules-load.d/truebearing-android.conf /etc/modprobe.d/truebearing-android.conf`
and `rm ~/.config/truebearing/optin-android`. On Debian 13 the backports source can go too:
`sudo rm /etc/apt/sources.list.d/truebearing-backports.sources`.
