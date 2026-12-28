"""Resume OCR and audit coverage against every source file."""
import engine
from audit_library import audit

if __name__=="__main__":
    engine.init()
    engine.index(True)
    import local_server
    local_server.start()
    engine.embed()
    audit()
