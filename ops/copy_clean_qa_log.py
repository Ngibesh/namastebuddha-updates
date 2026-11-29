from pathlib import Path
import shutil

src = Path(
    r"C:\Users\hp\.local\share\opencode\shell\91a1b18fd2aa04fa18444969258e326581f7c07f\sh_226e447f9001AHpXsbXde2Xt8n.out"
)
dst = Path(r"F:\NamasteBuddhaERP\ops\qa_tmp\full_qa_final_clean.log")
shutil.copyfile(src, dst)
print("COPIED", dst, dst.stat().st_size)
