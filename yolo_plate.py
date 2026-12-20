import cv2
from ultralytics import YOLO
import easyocr
import re

print("Loading YOLO + EasyOCR...")

# 1. YOLO - Vehicle Detection
model = YOLO('yolov8n.pt')
reader = easyocr.Reader(['en'], gpu=False)

IMAGE = 'bike.jpg'
img = cv2.imread(IMAGE)

print("\n--- STEP 1: YOLO Vehicle Detection ---")
# Classes: 2=Car, 3=Bike, 5=Bus, 7=Truck
# Lower confidence + No class filter = Detect any vehicle, even partial
results = model(img, conf=0.25, verbose=False)[0]

# Debug: Show what YOLO sees
for b in results.boxes:
    print(f"Detected: {model.names[int(b.cls[0])]} | Conf: {float(b.conf[0]):.2f}")

if len(results.boxes) == 0:
    print("No vehicle found, running OCR on full image directly...")
    ocr_results = reader.readtext(img)
    for (bbox, text, o_conf) in ocr_results:
        print(f"OCR Text: {text} | Confidence: {o_conf:.2f}")
else:
    for i, box in enumerate(results.boxes):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        cls = int(box.cls[0])
        conf = float(box.conf[0])
        label = model.names[cls]
        print(f"STEP 1 DONE: {label} Detected! Confidence: {conf:.2f}")

        # Crop the detected vehicle
        vehicle_crop = img[y1:y2, x1:x2]
        cv2.imwrite(f'vehicle_{i}.jpg', vehicle_crop)
        print(f"Vehicle Crop Saved: vehicle_{i}.jpg")

        print("\n--- STEP 2: Number Plate Recognition ---")
        # Run OCR only inside the vehicle crop
        ocr_results = reader.readtext(vehicle_crop)

        full_text = ""
        for (bbox, text, o_conf) in ocr_results:
            print(f"OCR Text: {text} | Confidence: {o_conf:.2f}")
            full_text += text + " "

        full_text = full_text.upper().replace(" ", "").replace("-", "")
        print(f"Full Text: {full_text}")

        # Pattern: KA05TS0136
        match = re.findall(r'[A-Z]{2}\d{1,2}[A-Z]{1,2}\d{4}', full_text)
        if match:
            print(f"\nFINAL RESULT: Vehicle = {label} | Plate = {match[0]}")
            print(f"Slot Allotted: C1 | Entry Recorded")
        else:
            # If not found in crop, try full image as fallback
            print("Not found in crop, trying full image...")
            ocr2 = reader.readtext(img)
            full2 = "".join([t for _, t, _ in ocr2]).upper().replace(" ", "")
            match2 = re.findall(r'[A-Z]{2}\d{1,2}[A-Z]{1,2}\d{4}', full2)
            if match2:
                print(f"\nFINAL RESULT: Vehicle = {label} | Plate = {match2[0]}")
            else:
                print(f"Plate pattern not found. Detected: {full2}")

print("\n--- PROJECT FLOW DONE ---")