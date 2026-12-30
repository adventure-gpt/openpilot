# Wi-Fi that needs a sign-in

A restaurant's Wi-Fi often shows a sign-in page first. The 3X can't open it. Before this, such a Wi-Fi took the internet away: it goes before cellular
(metric 600 against 1000), so search, routes and the cloud only met the sign-in page, until the 3X left that Wi-Fi.

**Skip Wi-Fi Without Internet** (Settings, Whiskers, Setup; on by default) is in `openpilot/system/networkd.py`:

- Over the Wi-Fi itself, with the Wi-Fi's own name server, it asks `connectivitycheck.gstatic.com` or `cp.cloudflare.com` for a page that is always
  empty (status 204). Any other answer is a sign-in page. No answer is no internet.
- It takes two such answers in a row, one from each service. A sign-in page is found in about two seconds, a Wi-Fi that says nothing in 10 to 20. Until
  then the Wi-Fi is used, as before.
- Then the Wi-Fi's default route goes to metric 2000, behind cellular, and names are looked up over cellular. The 3X stays on that Wi-Fi, so a phone on it
  still reaches the phone page.
- It asks again every 15 seconds, and goes back to the Wi-Fi after two good answers. While all is well it asks once a minute.
- Without cellular the Wi-Fi stays first: there is nothing better.
- Everything that saves data on cellular does so meanwhile, as `deviceState.networkType` follows the default route. Full videos wait.
- On the driving screen, once in a drive for 6 seconds and without a sound: "Wi-Fi Needs a Sign-In, Using cellular until then". A Wi-Fi without any answer
  gets no message there: mostly the car is just leaving it. Settings, Network says either under the network's name.

It can't sign in. A network that knows these two addresses and lets only them through looks like a good one.

## Installing it

`networkd` keeps running when openpilot restarts, and the new one waits for the old one to end. **The 3X has to be restarted once after the update.**

## How it was checked

`whiskers/tests/test_wifi_sign_in.py`, most of all `TestRoutes`: Linux's own routes in a network of its own, with a restaurant's Wi-Fi on one side and
cellular on the other, and a plain connection that shows which way everything goes. It needs Linux and the right to make such a network, and is skipped
elsewhere, also on GitHub: run it in WSL as root. Not checked yet: a real sign-in page, and the 3X.
