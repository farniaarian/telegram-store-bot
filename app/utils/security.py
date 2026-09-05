def is_valid_image(file_bytes: bytes) -> bool:
    """
    Check if the uploaded file is a valid image (JPEG, PNG, WEBP) by reading its magic bytes.
    """
    # JPEG magic bytes: FF D8 FF
    if file_bytes.startswith(b'\xff\xd8\xff'):
        return True
    
    # PNG magic bytes: 89 50 4E 47 0D 0A 1A 0A
    if file_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
        return True
        
    # WEBP magic bytes: RIFF .... WEBP
    if file_bytes.startswith(b'RIFF') and file_bytes[8:12] == b'WEBP':
        return True
        
    return False
