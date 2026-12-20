import cv2
cap = cv2.VideoCapture('test.mp4')
success, frame = cap.read()
cv2.imwrite('bike.jpg', frame)
print("Done! bike.jpg saved")