
import time
import mss
from PIL import Image
from rapidocr import RapidOCR

def main():
    print("Initializing OCR...")
    engine = RapidOCR()

    print("Capturing screen in 3 seconds...")
    time.sleep(3)

    # Capture primary monitor
    with mss.MSS() as screen:
        monitor = screen.monitors[1]
        screenshot = screen.grab(monitor)
        image = Image.frombytes(
            "RGB",
            screenshot.size,
            screenshot.rgb
        )

    # Save screenshot for inspection
    image.save("test_screenshot.png")

    print("Running OCR...")
    start = time.perf_counter()

    result = engine(image)

    elapsed = time.perf_counter() - start

    print("\n===== OCR RESULT =====")

    if result.txts:
        for index, text in enumerate(result.txts):
            score = result.scores[index]
            print(f"{index + 1}. {text} (confidence: {score:.2f})")
    else:
        print("No text detected.")

    print(f"\nProcessing time: {elapsed:.3f} seconds")
    print("Screenshot saved: test_screenshot.png")

if __name__ == "__main__":
    main()

import time
import mss
from PIL import Image
from rapidocr import RapidOCR

def main():
    print("Initializing OCR...")
    engine = RapidOCR()

    print("Capturing screen in 3 seconds...")
    time.sleep(3)

    # Capture primary monitor
    with mss.mss() as screen:
        monitor = screen.monitors[1]
        screenshot = screen.grab(monitor)
        image = Image.frombytes(
            "RGB",
            screenshot.size,
            screenshot.rgb
        )

    # Save screenshot for inspection
    image.save("test_screenshot.png")

    print("Running OCR...")
    start = time.perf_counter()

    result = engine(image)

    elapsed = time.perf_counter() - start

    print("\n===== OCR RESULT =====")

    if result.txts:
        for index, text in enumerate(result.txts):
            score = result.scores[index]
            print(f"{index + 1}. {text} (confidence: {score:.2f})")
    else:
        print("No text detected.")

    print(f"\nProcessing time: {elapsed:.3f} seconds")
    print("Screenshot saved: test_screenshot.png")

if __name__ == "__main__":
    main()
