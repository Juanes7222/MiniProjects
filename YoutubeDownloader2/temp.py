import os

path = "./hermana"
new_path = "./hermana/canciones"
   
os.makedirs(new_path, exist_ok=True)

folders = os.listdir(path)

for folder in folders:
    folder_path = os.path.join(path, folder)
    if os.path.isdir(folder_path):
       for file in os.listdir(folder_path):
            file_path = os.path.join(folder_path, file)
            new_file_path = os.path.join(new_path, file)
            if os.path.isfile(new_file_path):
                print(f"File {new_file_path} already exists. Skipping.")
                continue
            os.rename(file_path, new_file_path)
            print(f"Moved {file_path} to {new_file_path}")