from vision import scan_image, scan_video

print("=== TEST 1: IMAGE ===")
with open("bike.jpg", "rb") as f:
    result = scan_image(f.read(), "yolov8n.pt", "yolov8n.pt")
    print(f"IMAGE RESULT: {result}")

print("\n=== TEST 2: VIDEO ===")
with open("test.mp4", "rb") as f:
    result2 = scan_video(f.read(), ".mp4", "yolov8n.pt", "yolov8n.pt")
    print(f"VIDEO RESULT: {result2}")