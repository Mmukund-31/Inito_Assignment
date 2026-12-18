"""Extract the assignment's sample data into ./data (works on any OS, standard library only).

    python tools/get_data.py path/to/sample-data.zip [--out data]

Copies every .txt file in the ZIP (reports-week1..4.txt, labelled-sample.txt) into the output folder,
flattening whatever folders the ZIP uses.
"""
import argparse
import os
import shutil
import zipfile


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("zip_path")
    ap.add_argument("--out", default="data")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    count = 0
    with zipfile.ZipFile(args.zip_path) as z:
        for info in z.infolist():
            name = os.path.basename(info.filename)
            if info.is_dir() or not name.endswith(".txt"):
                continue
            with z.open(info) as src, open(os.path.join(args.out, name), "wb") as dst:
                shutil.copyfileobj(src, dst)
            print(f"  {os.path.join(args.out, name)}")
            count += 1
    print(f"{count} files extracted to {args.out}/")


if __name__ == "__main__":
    main()
