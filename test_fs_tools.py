"""Quick manual test for fs_tools.py. Run: python test_fs_tools.py"""

from fs_tools import list_files, read_file, search_in_file, write_file

DIR = "resumes"

# 1. write_file (creates the folder automatically)
print("WRITE :", write_file(f"{DIR}/john.txt", "John Doe\n5 years Python experience.\nKnows Java too."))

# 2. list_files
print("LIST  :", list_files(DIR))
print("LIST .docx:", [f["name"] for f in list_files(DIR, ".docx")])

# 3. read_file
result = read_file(f"{DIR}/Abhijeet_Kumar_Resume.docx")
print("READ  :", result["success"], result["metadata"])
print("TEXT  :", result["content"])

# 4. search_in_file (case-insensitive)
print("SEARCH:", search_in_file(f"{DIR}/Abhijeet_Kumar_Resume.docx", "Java"))

# 5. error handling
print("ERROR :", read_file("does_not_exist.pdf"))

# To test a real resume, uncomment and change the path:
# print(read_file("resumes/your_resume.pdf"))
