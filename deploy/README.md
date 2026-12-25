# The demo with our kit

| Device | Role | What runs on it |
|---|---|---|
| Raspberry Pi 4 (4 GB) with the touchscreen | Tenant 1, Flat 101, **real DHT11** | Everything: sensors, alerts, web pages |
| Laptop | Admin dashboard, and our AI model | A browser, and `llama-server` |
| Phone 1 | Tenant 2, Flat 102, simulated sensors | A browser |
| Phone 2 | Tenant 3, Flat 201, simulated sensors | A browser |

All four must be on the **same Wi-Fi**. Many venue networks stop devices from reaching each other, so bring a phone hotspot or a small router. The connection is not encrypted.

**None of these steps has been tried on a real Pi yet.**

## Once, on the Pi

1. Find the GPIO number of the DHT11's data wire. It is in your own test script: `board.D4` means 4.
2. Stop your own script. Two programs cannot use the pin.
3. Get the project, then run the setup with that number:

   ```bash
   git clone -b feat/m0-foundation https://github.com/Nehagowda06/SIC.git && cd SIC
   bash deploy/setup.sh 4
   sudo reboot
   ```

4. The monitor opens full screen and asks for a code.

Did the sensor start? This must print a number such as `31700` (31.7 °C). An error now and then is normal:

```bash
cat /sys/bus/iio/devices/iio:device*/in_temp_input
```

If most readings fail, use shorter wires, seat the plugs firmly, and power the module from 3.3 V (pin 1), not 5 V.

## Connect the screens

1. On the laptop, open `http://<the Pi's address>:8000/dashboard/`. The passcode is in `.env` on the Pi. `hostname -I` on the Pi prints its address.
2. Choose **Manager**, **Screens**, and make a code for each flat.
3. Type the Flat 101 code on the Pi's screen. Open `http://<the Pi's address>:8000/` on each phone and type its code.

A screen stays connected after a restart.

## Our AI model, on the laptop

```powershell
data\tools\llama\llama-server.exe -m data\models\copilot.gguf --host 0.0.0.0 --port 8081 -c 4096 --jinja --reasoning-budget 0
```

Allow it for private networks if Windows asks. In `.env` on the Pi, set `COPILOT_PROVIDER=own` and `OWN_LLM_URL=http://<the laptop's address>:8081/v1`, then `sudo systemctl restart copilot-api`. If the laptop is away, the built-in answers still work.

## If something is wrong

```bash
systemctl status 'copilot-*'
journalctl -u copilot-edge@flat-101 -n 50
```
