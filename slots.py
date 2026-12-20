import cv2
from ultralytics import YOLO

model = YOLO('yolov8n.pt')

# Parking video / photo
cap = cv2.VideoCapture('test.mp4')

# Nin parking slots - Iga test ge 4 slots anko
slots = [(100,100,300,250), (350,100,550,250), (600,100,800,250), (850,100,1050,250)]

while True:
    ret, frame = cap.read()
    if not ret: break
    results = model(frame, conf=0.5, classes=[2,3,5,7], verbose=False)[0]
    
    occupied = 0
    for (x1,y1,x2,y2) in slots:
        is_occupied = False
        for box in results.boxes:
            bx1,by1,bx2,by2 = map(int, box.xyxy[0])
            cx, cy = (bx1+bx2)//2, (by1+by2)//2
            if x1 < cx < x2 and y1 < cy < y2:
                is_occupied = True
        color = (0,0,255) if is_occupied else (0,255,0)
        label = "OCCUPIED" if is_occupied else "EMPTY"
        if is_occupied: occupied += 1
        cv2.rectangle(frame, (x1,y1), (x2,y2), color, 3)
        cv2.putText(frame, label, (x1, y1-10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
    
    cv2.putText(frame, f"Empty: {len(slots)-occupied} / {len(slots)}", (20,40), cv2.FONT_HERSHEY_SIMPLEX, 1, (255,255,255), 2)
    cv2.imwrite('slots_result.jpg', frame)
    break

print(f"DONE! Empty: {len(slots)-occupied} / {len(slots)}")
print("Photo saved: slots_result.jpg")