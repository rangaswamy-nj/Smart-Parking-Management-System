# Parkwise — Smart Parking Management Demo

A phone-friendly parking management web app built with Python and Flask. It opens directly to the parking dashboard and includes vehicle entry and checkout, dedicated bike/car/bus spaces, live occupancy, directions, advance reservations, plate search, fee calculations, and ticket generation.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000> to use the dashboard.

The app creates `instance/parking.sqlite3` automatically. Run the tests with `python -m unittest discover -s tests`.

## Video and live camera recognition

Install the optional computer-vision packages with `pip install -r requirements-vision.txt`. The app loads its pretrained weights from `pretrained-models/vehicle.pt` and `pretrained-models/plate.pt`; `SPMS_VEHICLE_MODEL` and `SPMS_PLATE_MODEL` can override these paths. Vehicle labels include motorcycle, car, and bus; plate OCR uses EasyOCR.

Open **Vehicle entries** to upload an entrance video or start the browser camera. Videos are limited to 64 MB and three minutes; up to 24 frames are analyzed, and temporary video files are removed after processing. Camera access requires localhost or HTTPS. The app does not save uploaded video or camera frames.

When a paid reservation matches the detected plate, the vehicle is checked into its reserved space and shown the reserved-space directions. Otherwise, a free compatible space is assigned. The included vehicle and plate weights are third-party pretrained models; their source and licenses are listed below. Recognition does not create an entry if model loading fails.

Pretrained weights:

- Vehicle detection: [kushagrahere/vehicle-detection-yolov8](https://huggingface.co/kushagrahere/vehicle-detection-yolov8), MIT-declared weights.
- Plate detection: [Koushim/yolov8-license-plate-detection](https://huggingface.co/Koushim/yolov8-license-plate-detection), MIT-declared weights.
- The Ultralytics inference package is AGPL-3.0; review its [license](https://www.ultralytics.com/license) before distributing or deploying this app. Its terms allow academic coursework when the applicable AGPL conditions are followed; private/commercial use may require an Enterprise License.

## Demo limitations

Recognition accuracy depends on lighting, camera angle, plate format, and model training data. Verify detections before relying on them for real operations. Payments are simulated and do not charge a payment method. This prototype does not include authentication; add access controls before exposing it beyond a trusted local environment.
