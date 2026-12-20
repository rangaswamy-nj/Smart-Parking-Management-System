import easyocr, cv2

# YOLO output inda ondu frame thogo, athva nin bike photo
reader = easyocr.Reader(['en'], gpu=False)
print("Reading Plate...")

# Nin photo path hakku - ex: bike.jpg
result = reader.readtext('bike.jpg')
for box, text, conf in result:
    print(f"Plate: {text} | Confidence: {conf:.2f}")