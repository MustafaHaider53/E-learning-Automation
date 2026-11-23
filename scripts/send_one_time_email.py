import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from pathlib import Path

def main():
    root = Path(__file__).resolve().parent.parent
    html_file = root / "email_data" / "indes.html"
    image_file = root / "email_data" / "unnamed.png"

    sender_email = os.environ.get("SENDER_EMAIL", "msb.mukhayyam53@gmail.com")
    sender_password = os.environ.get("SENDER_PASSWORD", "xkmwvvpqpnypvyhd")
    recipient_email = os.environ.get("RECIPIENT_EMAIL", "ammarhardware52@gmail.com")
    subject = "Your online ikhtebaar details"

    html_content = html_file.read_text(encoding="utf-8")

    # Replace local image path with inline CID reference
    cid_image = "elearning_logo"
    html_content = html_content.replace("/Users/mustafahaider/flase_email/unnamed.png", f"cid:{cid_image}")

    msg_root = MIMEMultipart("related")
    msg_root["Subject"] = subject
    msg_root["From"] = sender_email
    msg_root["To"] = recipient_email

    msg_alt = MIMEMultipart("alternative")
    msg_root.attach(msg_alt)

    msg_html = MIMEText(html_content, "html", "utf-8")
    msg_alt.attach(msg_html)

    if image_file.exists():
        with open(image_file, "rb") as img:
            msg_img = MIMEImage(img.read())
            msg_img.add_header("Content-ID", f"<{cid_image}>")
            msg_img.add_header("Content-Disposition", "inline", filename="unnamed.png")
            msg_root.attach(msg_img)

    print(f"Connecting to smtp.gmail.com:465 via SSL...")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
        server.login(sender_email, sender_password)
        print(f"Logged in as {sender_email}. Sending email to {recipient_email}...")
        server.send_message(msg_root)
        print(f"✅ Email successfully delivered to {recipient_email}!")

if __name__ == "__main__":
    main()
