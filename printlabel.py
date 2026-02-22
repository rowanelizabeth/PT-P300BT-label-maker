import sys
import os
import re
import argparse
import serial
import platform
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pdf2image import convert_from_path

from labelmaker import do_print_job, reset_printer


def get_config_path():
    """Get the path to the configuration file."""
    # Store config in the project directory
    project_dir = Path(__file__).parent
    return project_dir / '.pt-p300bt-config.json'


def read_config():
    """Read configuration from file."""
    config_path = get_config_path()
    if config_path.exists():
        try:
            with open(config_path, 'r') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return {}
    return {}


def write_config(config):
    """Write configuration to file."""
    config_path = get_config_path()
    try:
        with open(config_path, 'w') as f:
            json.dump(config, f, indent=2)
        return True
    except IOError:
        return False


def is_valid_port(port):
    """
    Check if a string looks like a valid serial port name.
    Returns True for COM ports (Windows) or /dev/ttyS* or /dev/rfcomm* (Linux/WSL).
    """
    if not port:
        return False
    # Check for Windows COM ports (COM1, COM2, etc.)
    if re.match(r'^COM\d+$', port, re.IGNORECASE):
        return True
    # Check for Linux/WSL serial ports (/dev/ttyS*, /dev/rfcomm*)
    if re.match(r'^/dev/(ttyS|rfcomm)\d+$', port):
        return True
    return False


def looks_like_font(filename):
    """
    Check if a string looks like a font file name.
    Returns True if it ends with common font extensions.
    """
    if not filename:
        return False
    return filename.lower().endswith(('.ttf', '.otf', '.ttc', '.woff', '.woff2'))


def find_font_file(font_path):
    """
    Validate and find a font file.
    Returns the full path to the font file if found.
    Raises FileNotFoundError with helpful message if not found.
    """
    if not font_path:
        raise FileNotFoundError('Font path is empty')
    
    # If it's already an absolute path and exists, return it
    font_path_obj = Path(font_path)
    if font_path_obj.is_absolute() and font_path_obj.exists():
        return str(font_path_obj)
    
    # If it's a relative path and exists, return the absolute path
    if font_path_obj.exists():
        return str(font_path_obj.resolve())
    
    # Try to find it in common system font directories
    font_dirs = get_system_font_directories()
    
    # Search in font directories
    font_name_lower = font_path.lower()
    font_name_no_ext = font_path_obj.stem.lower()
    
    for font_dir in font_dirs:
        if not font_dir.exists():
            continue
        
        # Try exact match first (case-insensitive)
        font_file = font_dir / font_path
        if font_file.exists():
            return str(font_file.resolve())
        
        # Try with common extensions if not already present
        extensions_to_try = ['.ttf', '.otf', '.ttc']
        if not any(font_name_lower.endswith(ext) for ext in extensions_to_try):
            # Font name doesn't have extension, try adding common ones
            for ext in extensions_to_try:
                font_file = font_dir / (font_path + ext)
                if font_file.exists():
                    return str(font_file.resolve())
        
        # Try case-insensitive search by stem name
        for ext in extensions_to_try:
            # Search for files matching the font name (case-insensitive)
            try:
                for font_file in font_dir.rglob('*' + ext):
                    if font_file.is_file() and font_file.stem.lower() == font_name_no_ext:
                        return str(font_file.resolve())
            except (OSError, PermissionError):
                # Skip directories we can't access
                continue
    
    # Font not found - provide helpful error message
    error_msg = f'Font file not found: "{font_path}"\n'
    error_msg += 'Please provide the full path to the font file.\n'
    if font_dirs:
        error_msg += f'Common font directories:\n'
        for font_dir in font_dirs:
            if font_dir.exists():
                error_msg += f'  - {font_dir}\n'
    
    raise FileNotFoundError(error_msg)


def validate_font(font_path):
    """
    Validate that a font file exists and can be loaded.
    Returns the validated font path.
    Raises FileNotFoundError or OSError if font cannot be found or loaded.
    """
    # Find the font file
    font_file = find_font_file(font_path)
    
    # Try to load it to ensure it's a valid font
    try:
        # Try loading with a test size to validate it's a proper font file
        test_font = ImageFont.truetype(font_file, 12)
        return font_file
    except OSError as e:
        raise OSError(f'Font file found but cannot be loaded: "{font_file}" - {e}')
    except Exception as e:
        raise Exception(f'Unexpected error loading font "{font_file}": {e}')


def get_system_font_directories():
    """
    Get list of system font directories based on the operating system.
    Returns a list of Path objects.
    """
    system = platform.system()
    font_dirs = []
    
    if system == 'Windows':
        windir = os.environ.get('WINDIR', 'C:\\Windows')
        font_dirs = [
            Path(windir) / 'Fonts',
            Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft' / 'Windows' / 'Fonts',
        ]
    elif system == 'Darwin':  # macOS
        font_dirs = [
            Path('/System/Library/Fonts'),
            Path('/Library/Fonts'),
            Path.home() / 'Library' / 'Fonts',
        ]
    else:  # Linux and others
        font_dirs = [
            Path('/usr/share/fonts'),
            Path('/usr/local/share/fonts'),
            Path.home() / '.fonts',
            Path.home() / '.local' / 'share' / 'fonts',
        ]
    
    return [d for d in font_dirs if d.exists()]


def list_available_fonts(filter_pattern=None):
    """
    List all available font files in system font directories.
    Returns a list of tuples (font_name, font_path).
    If filter_pattern is provided, only fonts matching the pattern are returned.
    """
    font_dirs = get_system_font_directories()
    fonts = []
    seen_fonts = set()  # Track by lowercase name to avoid duplicates
    
    font_extensions = ['.ttf', '.otf', '.ttc']
    
    for font_dir in font_dirs:
        try:
            for font_file in font_dir.rglob('*'):
                if not font_file.is_file():
                    continue
                
                if font_file.suffix.lower() not in font_extensions:
                    continue
                
                font_name = font_file.stem
                font_name_lower = font_name.lower()
                
                # Skip duplicates (case-insensitive)
                if font_name_lower in seen_fonts:
                    continue
                
                # Apply filter if provided
                if filter_pattern:
                    if filter_pattern.lower() not in font_name_lower:
                        continue
                
                # Try to validate it's a loadable font
                try:
                    test_font = ImageFont.truetype(str(font_file), 12)
                    fonts.append((font_name, str(font_file.resolve())))
                    seen_fonts.add(font_name_lower)
                except (OSError, IOError):
                    # Skip invalid font files
                    continue
        except (OSError, PermissionError):
            # Skip directories we can't access
            continue
    
    # Sort by font name
    fonts.sort(key=lambda x: x[0].lower())
    return fonts


def normalize_com_port(port):
    r"""
    Normalize COM port name for Windows.
    On Windows, COM ports 10 and above need the \\.\ prefix.
    """
    # Check if it's a COM port (case insensitive)
    match = re.match(r'^COM(\d+)$', port, re.IGNORECASE)
    if match:
        # Only normalize on Windows
        if platform.system() == 'Windows':
            port_num = int(match.group(1))
            # COM ports 10+ need the \\.\ prefix on Windows
            if port_num >= 10:
                return f'\\\\.\\{port.upper()}'
    return port


def set_args():
    """
    Similar to parse_args() in labelmaker, with the addition of
    two other parameters and some change in the help.
    """
    p = argparse.ArgumentParser()
    p.add_argument(
        'comport',
        metavar='COM_PORT',
        nargs='?',
        help='Printer COM port. If not provided, will use the port from configuration file. Use --setup to configure.'
    )
    p.add_argument(
        'fontname',
        metavar='FONT_NAME',
        nargs='?', default='arial.ttf',
        help='Pathname of the used TrueType or OpenType font.'
    )
    p.add_argument(
        'text_to_print',
        metavar='TEXT_TO_PRINT',
        nargs='*',
        help='Text to be printed. UTF8 characters are accepted.'
    )
    p.add_argument(
        '-u', '--unicode',
        help='Use Unicode escape sequences in TEXT_TO_PRINT.',
        action='store_true'
    )
    p.add_argument(
        '-l', '--lines',
        help='Add horizontal lines for drawing area (dotted red) and tape (cyan).',
        action='store_true'
    )
    p.add_argument(
        '-s', '--show',
        help='Show the created image. (If also using -n, terminate.)',
        action='store_true'
    )
    p.add_argument(
        '-c', '--show-conv',
        help='Show the converted image. (If also using -n, terminate.)',
        action='store_true'
    )
    p.add_argument(
        '-i', '--image',
        metavar='FILE_NAME',
        help='Image file to print. If this option is used (legacy mode), TEXT_TO_PRINT and FONT_NAME are ignored.'
    )
    p.add_argument(
        '-M', '--merge',
        metavar='FILE_NAME',
        action='append',
        help='Merge the image file before the text. Can be used multiple times.'
    )
    p.add_argument(
        '-R', '--resize',
        type=float,
        metavar='FLOAT',
        help='With image merge, additionaly resize it (floating point number).',
        default = 1.0
    )
    p.add_argument(
        '-X', '--x-merge',
        type=int,
        metavar='DOTS',
        help='With image merge, shift right the image of X dots.',
        default = 0
    )
    p.add_argument(
        '-Y', '--y-merge',
        metavar='DOTS',
        type=int,
        help='With image merge, shift down the image of Y dots.',
        default = 12
    )
    p.add_argument(
        '-S', '--save',
        metavar='FILE_NAME',
        help='Save the produced image to a PNG file.'
    )
    p.add_argument(
        '-n', '--no-print',
        help='Only configure the printer and send the image but do not send print command.',
        action='store_true'
    )
    p.add_argument(
        '-F', '--no-feed',
        help='Disable feeding at the end of the print (chaining).',
        action='store_true'
    )
    p.add_argument(
        '-a', '--auto-cut',
        help='Enable auto-cutting (or print label boundary on e.g. PT-P300BT).',
        action='store_true'
    )
    p.add_argument(
        '-m', '--end-margin',
        metavar='DOTS',
        help='End margin (in dots).',
        default=0,
        type=int
    )
    p.add_argument(
        '-r', '--raw',
        help='Send the image to printer as-is without any pre-processing.',
        action='store_true'
    )
    p.add_argument(
        '-C', '--nocomp',
        help='Disable compression.',
        action='store_true'
    )
    p.add_argument(
        '--fill-color',
        dest="fill",
        help='Fill color for the text (e.g., "white"; default = "black").',
        default="black",
    )
    p.add_argument(
        '--stroke-fill',
        help='Stroke Fill color for the text (e.g., "black"; default = None).',
        default=None,
    )
    p.add_argument(
        '--stroke-width',
        help='Width of the text stroke (e.g., 1 or 2).',
        type=int,
        default=0,
    )
    p.add_argument(
        '--text-size',
        help='Horizontally stretch the text to fit the specified size.',
        metavar='MILLIMETERS',
        type=int,
        default=None,
    )
    p.add_argument(
        '--font-scale',
        type=float,
        default=None,
        metavar='NUMBER',
        help='Scale font size by specified percentage (default: 100%%)'
    )
    p.add_argument(
        '--h-padding',
        type=int,
        default=5,
        metavar='DOTS',
        help='Define custom left and right horizontal padding in pixels'
        ' (default: 5 pixels left and 5 pixels right)'
    )
    p.add_argument(
        '--v-shift',
        type=int,
        default=0,
        metavar='DOTS',
        help='Define relative vertical traslation in pixels'
        ' (default is to vertically center the font)'
    )
    p.add_argument(
        '--white-level',
        help='Minimum pixel value to consider it "white" when'
        ' cropping the image. Set it to a value close to 255. (Default: 240)',
        metavar='NUMBER',
        type=int,
        default=240,
    )
    p.add_argument(
        '--threshold',
        help='Custom thresholding when converting the image to binary, to'
        ' manually decide which pixel values become black or white'
        ' (Default: 75)',
        metavar='NUMBER',
        type=int,
        default=75,
    )
    p.add_argument(
        '--setup',
        metavar='COM_PORT',
        help='Configure and save the printer COM port for future use.'
        ' Example: --setup COM10'
    )
    p.add_argument(
        '--setup-font',
        metavar='FONT_NAME',
        help='Configure and save the default font for future use.'
        ' Example: --setup-font "arial.ttf"'
    )
    p.add_argument(
        '--list-fonts',
        nargs='?',
        const='',
        metavar='FILTER',
        help='List all available fonts. Optionally filter by name (case-insensitive).'
        ' Example: --list-fonts arial'
    )
    return p


def process_image(image_path, resize, white_level, target_height):
    # Determines if the image is a PDF and converts it to PNG if necessary
    if image_path.lower().endswith('.pdf'):
        image_path = convert_pdf(image_path)  # Sends image_path to convert_pdf() and returns the output_filename

    # Open the image
    img = Image.open(image_path)
    
    # Convert the image to RGBA to ensure it has an alpha channel
    img = img.convert("RGBA")
    pixels = img.load()

    # Create a new white background image with the same size as the original
    white_background = Image.new("RGBA", img.size, (255, 255, 255, 255))
    
    # Paste the original image onto the white background
    white_background.paste(img, (0, 0), img)
    
    # Now 'white_background' has no transparency (transparency is replaced by white)
    img = white_background
    
    # Convert the image to grayscale
    img = img.convert("L")  # "L" mode is for grayscale images
    
    # Get image dimensions
    width, height = img.size

    # Initialize the bounding box coordinates
    left, top, right, bottom = width, height, 0, 0
    
    # Iterate over each pixel to find the bounding box of non-white pixels
    for y in range(height):
        for x in range(width):
            pixel = img.getpixel((x, y))
            
            # White pixels in grayscale have a value close to 255
            if pixel < white_level:  # Consider pixels that are not white
                left = min(left, x)
                right = max(right, x)
                top = min(top, y)
                bottom = max(bottom, y)
    
    # Crop the image to the bounding box
    if right > left and bottom > top:
        cropped_img = img.crop((left, top, right + 1, bottom + 1))
        
        # Get the size of the cropped image
        cropped_width, cropped_height = cropped_img.size
        
        # Calculate the new width to maintain the aspect ratio with target height
        aspect_ratio = cropped_width / cropped_height
        new_width = int(target_height * aspect_ratio)
        
        # Resize the image to target height while maintaining aspect ratio
        return cropped_img.resize(
            (int(new_width * resize), int(target_height * resize)),
            Image.Resampling.LANCZOS
        )
    else:
        print("No content detected to crop.")
    return None

def convert_pdf(filename):
    # Converts the first page of a PDF to a PNG, returns PNG
    output_filename = filename.replace('.pdf', '.png')
    images = convert_from_path(filename, dpi=300, first_page=1, last_page=1) # used defaults, 300dpi may even be overkill for labels
    images[0].save(output_filename, "PNG")
    return output_filename

def main():
    p = set_args()
    args = p.parse_args()
    
    # Handle list-fonts mode
    if args.list_fonts is not None:
        filter_pattern = args.list_fonts if args.list_fonts else None
        fonts = list_available_fonts(filter_pattern)
        
        if not fonts:
            if filter_pattern:
                print(f'No fonts found matching "{filter_pattern}".')
            else:
                print('No fonts found in system font directories.')
            return
        
        print(f'Available fonts{" (filtered)" if filter_pattern else ""}:')
        print('=' * 70)
        
        # Group fonts by first letter for better readability
        current_letter = None
        for font_name, font_path in fonts:
            first_letter = font_name[0].upper() if font_name else '?'
            if first_letter != current_letter:
                if current_letter is not None:
                    print()  # Blank line between groups
                print(f'\n[{first_letter}]')
                current_letter = first_letter
            
            # Truncate path if too long, show just the filename
            path_display = font_path
            if len(path_display) > 60:
                path_display = '...' + path_display[-57:]
            print(f'  {font_name:<30} {path_display}')
        
        print(f'\nTotal: {len(fonts)} font(s) found.')
        if filter_pattern:
            print(f'Use: python printlabel.py --list-fonts to see all fonts.')
        return
    
    # Handle setup mode
    if args.setup or args.setup_font:
        config = read_config()  # Read existing config to preserve other settings
        if args.setup:
            config['port'] = args.setup
        if args.setup_font:
            # Validate font before saving configuration
            try:
                validated_font = validate_font(args.setup_font)
                config['font'] = validated_font
            except (FileNotFoundError, OSError) as e:
                p.error(f'Cannot configure font: {e}')
            except Exception as e:
                p.error(f'Error validating font: {e}')
        
        if write_config(config):
            if args.setup:
                print(f'Printer port configured: {args.setup}')
            if args.setup_font:
                validated_font = config.get('font', args.setup_font)
                print(f'Default font configured: {validated_font}')
            if args.setup and args.setup_font:
                print('You can now use the tool without specifying the port or font.')
            elif args.setup:
                print('You can now use the tool without specifying the port.')
            elif args.setup_font:
                print('You can now use the tool without specifying the font.')
        else:
            p.error('Failed to save configuration.')
        return
    
    # Get port and font from args or config
    config = read_config()
    config_port = config.get('port')
    config_font = config.get('font')
    
    # Intelligently parse positional arguments
    # Collect all positional arguments (what argparse parsed)
    positional_args = []
    if args.comport:
        positional_args.append(args.comport)
    if args.fontname and args.fontname != 'arial.ttf':
        positional_args.append(args.fontname)
    if args.text_to_print:
        positional_args.extend(args.text_to_print)
    
    # If we have configured port and font, intelligently parse
    if config_port and config_font:
        if positional_args:
            # Check if first arg looks like a font (user wants to override font)
            if looks_like_font(positional_args[0]):
                # First arg is font override, rest is text
                args.fontname = positional_args[0]
                args.text_to_print = positional_args[1:] if len(positional_args) > 1 else []
            else:
                # All positional args are text (use configured font)
                args.text_to_print = positional_args
                args.fontname = config_font
        else:
            # No positional args, use configured values
            args.fontname = config_font
            if not hasattr(args, 'text_to_print') or not args.text_to_print:
                args.text_to_print = []
        port = config_port
    # If we have configured port but not font, first arg might be font or text
    elif config_port:
        if positional_args:
            if looks_like_font(positional_args[0]):
                # First arg is font, rest is text
                args.fontname = positional_args[0]
                args.text_to_print = positional_args[1:] if len(positional_args) > 1 else []
            else:
                # All args are text
                args.text_to_print = positional_args
                args.fontname = config_font if config_font else 'arial.ttf'
        else:
            # No positional args, use configured port and default font
            if not hasattr(args, 'text_to_print') or not args.text_to_print:
                args.text_to_print = []
            args.fontname = config_font if config_font else 'arial.ttf'
        port = config_port
    # If we have configured font but not port, first arg might be port or text
    elif config_font:
        if positional_args:
            if is_valid_port(positional_args[0]):
                # First arg is port, rest might be text
                port = positional_args[0]
                if len(positional_args) > 1:
                    args.text_to_print = positional_args[1:]
                else:
                    args.text_to_print = []
                args.fontname = config_font
            elif looks_like_font(positional_args[0]):
                # First arg is font, rest is text (but no port configured - error)
                port = None
                args.fontname = positional_args[0]
                args.text_to_print = positional_args[1:] if len(positional_args) > 1 else []
            else:
                # All args are text, but no port configured - error
                port = None
                args.text_to_print = positional_args
                args.fontname = config_font
        else:
            # No positional args, use configured font but need port
            if not hasattr(args, 'text_to_print') or not args.text_to_print:
                args.text_to_print = []
            args.fontname = config_font
            port = None
    # No config, parse traditionally
    else:
        port = args.comport
        # Check if the provided comport is actually a font file (common mistake)
        if port and looks_like_font(port):
            # The user provided a font name as the first argument instead of a port
            # Shift arguments: comport -> fontname, fontname -> text_to_print[0], etc.
            if not args.text_to_print:
                args.text_to_print = [args.fontname] if args.fontname != 'arial.ttf' else []
            else:
                args.text_to_print = [args.fontname] + args.text_to_print
            args.fontname = port
            port = None
        # Also check if port doesn't look like a valid port name
        elif port and not is_valid_port(port):
            # Port provided but doesn't look valid - might be a font name
            if looks_like_font(port) or not any(c.isdigit() for c in port):
                # Likely a font name, shift arguments
                if not args.text_to_print:
                    args.text_to_print = [args.fontname] if args.fontname != 'arial.ttf' else []
                else:
                    args.text_to_print = [args.fontname] + args.text_to_print
                args.fontname = port
                port = None
            else:
                # Port looks invalid but not clearly a font - show helpful error
                p.error(
                    f'Invalid COM port "{port}". '
                    'Expected format: COM<number> (Windows) or /dev/ttyS<number> or /dev/rfcomm<number> (Linux/WSL). '
                    'If you meant to specify a font, make sure to provide a COM port first. '
                    'You can configure a default port using: --setup COM_PORT'
                )
        
        if not port:
            port = config_port
            if not port:
                p.error(
                    'No COM port specified. Either provide it as an argument, '
                    'or configure it first using: --setup COM_PORT'
                )
        
        # Get font from config if using the default
        if args.fontname == 'arial.ttf' and config_font:
            args.fontname = config_font
    
    # Final check: ensure port is set
    if not port:
        port = config_port
        if not port:
            p.error(
                'No COM port specified. Either provide it as an argument, '
                'or configure it first using: --setup COM_PORT'
            )
    
    # Replace args.comport with the resolved port for the rest of the function
    args.comport = port
    
    # Ensure text_to_print is always a list
    if not hasattr(args, 'text_to_print') or args.text_to_print is None:
        args.text_to_print = []
    
    # Validate font file exists and can be loaded (skip if using legacy image mode)
    if args.image is None and args.fontname:
        try:
            args.fontname = validate_font(args.fontname)
        except (FileNotFoundError, OSError) as e:
            p.error(str(e))
        except Exception as e:
            p.error(f'Error validating font: {e}')
    
    data = None
    if args.image is None: # not using the legacy mode
        height_of_the_printable_area = 64  # px: number of vertical pixels of the PT-P300BT printer (9 mm)
        height_of_the_tape = 86  # 64 px / 9 mm * 12 mm (the borders over the printable area will not be printed)
        height_of_the_image = 88  # px (can be any value >= height_of_the_tape, but height_of_the_tape + 2 border lines is good)

        # Compute max TT font size to remain within height_of_the_printable_area
        font_size = 0
        font_height = 0
        print_border = (height_of_the_image - height_of_the_printable_area) / 2
        text = " ".join(args.text_to_print)
        if text:
            if args.unicode:
                text = text.encode().decode('unicode_escape')
            stop = False
            while font_height != height_of_the_printable_area:
                if font_height > height_of_the_printable_area:
                    font_size -= 1
                    stop = True
                else:
                    font_size += 1
                try:
                    font = ImageFont.truetype(
                        args.fontname, font_size, encoding='utf-8'
                    )
                except Exception as e:
                    p.error(f'Cannot load font "{args.fontname}" - {e}')
                font_width, font_height = font.getbbox(text, anchor="lt")[2:]
                if stop:
                    print(
                        "The max height of this text with font "
                        f'"{args.fontname}" is {font_height} dots'
                        f' instead of {height_of_the_printable_area}.')
                    break

            y_position = print_border
            if args.font_scale:
                scaled_font_size = int(
                    round(font_size * (args.font_scale / 100.0))
                )
                try:
                    font = ImageFont.truetype(
                        args.fontname, scaled_font_size, encoding='utf-8'
                    )
                except Exception as e:
                    p.error(f'Cannot load font "{args.fontname}" - {e}')
                font_width, font_height = font.getbbox(text, anchor="lt")[2:]

                # Vertically center text
                y_position = print_border + (
                    height_of_the_printable_area - font_height
                ) // 2

            # Create a drawing context for the image
            image = Image.new(
                "RGB",
                (
                    font_width + args.h_padding * 2 + 1 + args.end_margin,
                    height_of_the_image
                ),
                "white"
            )
            draw = ImageDraw.Draw(image)
            try:
                draw.text(
                    (args.h_padding, y_position + args.v_shift), text,
                    font=font,
                    fill=args.fill,
                    anchor="lt",
                    stroke_width=args.stroke_width,
                    stroke_fill=args.stroke_fill
                )
            except Exception as e:
                p.error(f"Invalid parameter: {e}")
            if args.text_size:
                text_size = (
                    int(args.text_size / 0.149)
                    - args.h_padding
                    - args.end_margin
                )  # mm to dot
                _, _, text_width, text_height = draw.textbbox(
                    (0, 0), text,
                    anchor="lt",
                    font=font,
                    stroke_width=args.stroke_width,
                )
                scale_factor = text_width / text_size
                image = image.transform(
                    (text_size + args.end_margin + args.h_padding, height_of_the_image),
                    Image.Transform.AFFINE,
                    (scale_factor, 0, 0, 0, 1, 0),
                )
                while image.getpixel((image.width - 1, 0)) == (0, 0, 0):
                    crop_box = (0, 0, image.width - 1, height_of_the_image)
                    image = image.crop(crop_box)
                draw = ImageDraw.Draw(image)
        else:  # null image
            image = Image.new(
                "RGB",
                (0, height_of_the_image),
                "white"
            )
            draw = ImageDraw.Draw(image)

        if args.merge:
            for i in reversed(args.merge):
                loaded_image = process_image(
                    i,
                    args.resize,
                    white_level=args.white_level,
                    target_height=height_of_the_printable_area
                )
                if not loaded_image:
                    p.error(f'Invalid image "{i}"')
                dst = Image.new(
                    "RGB",
                    (loaded_image.width + image.width, height_of_the_image),
                    "white"
                )
                dst.paste(loaded_image, (args.x_merge, args.y_merge))
                dst.paste(image, (loaded_image.width, 0))
                image = dst
            # Convert the image to binary
            draw = ImageDraw.Draw(image)

        if args.lines:
            # Draw ruler (in)
            draw.text(
                (0, 1), "in",
                anchor="la",
                fill="magenta"
            )
            x = -1
            i = 0
            while x < image.width:
                if x > 0:
                    draw.line(  # top
                        (
                            int(x), print_border - (4 if i % 4 else 9),
                            int(x), print_border - 2
                        ),
                        fill="magenta", width=2
                    )
                x += 43.18
                i += 1
            # Draw ruler (cm)
            draw.text(
                (0, 76), "cm",
                anchor="la",
                fill="magenta"
            )
            x = -1
            i = 0
            while x < image.width:
                if x > 0:
                    draw.line(
                        (
                            int(x), height_of_the_image - print_border + 1,
                            int(x), height_of_the_image - print_border
                            + (5 if i % 10 else 9)
                        ),
                        fill="magenta", width=2
                    )
                x += 68
                i += 1
            # Draw a dotted horizontal line over the top border and below the bottom border of the printable area
            for x in range(0, image.width, 5):
                draw.line(  # top
                    (x, print_border - 1, x + 1, print_border - 1),
                    fill="red", width=1
                )
                draw.line(
                    (  # bottom
                        x, height_of_the_image - print_border,
                        x + 1, height_of_the_image - print_border
                    ),
                    fill="red", width=1
                )
            # Draw a cyan line showing the tape borders
            tape_border = int((height_of_the_image - height_of_the_tape) / 2)
            if tape_border > 0:
                draw.line(
                    (0, tape_border - 1, image.width, tape_border - 1),
                    fill="cyan", width=1
                )
                draw.line(
                    (
                        0, height_of_the_image - tape_border,
                        image.width, height_of_the_image - tape_border
                    ),
                    fill="cyan", width=1
                )

        # Convert to greyscale and rotate/invert/mirror the image
        rotated_image = ImageOps.invert(
            image.convert('L', dither=Image.Dither.FLOYDSTEINBERG)
            .rotate(-90, expand=True, resample=Image.BICUBIC)
        )
        rotated_image = ImageOps.mirror(rotated_image)

        # Manual binarization with a threshold (smoother control of artifacts)
        bin_image = rotated_image.point(lambda p: p > args.threshold and 255)

        # Convert to '1' mode (binary image)
        binary_img = bin_image.convert('1')

        # Add padding to increase the height from height_of_the_image to 128
        # (similar to the last part of read_png() code in labelmaker_encode.py)
        w, h = binary_img.size
        padded = Image.new('1', (128, h))
        x, y = (128 - w) // 2, 0
        nw, nh = x + w, y + h
        padded.paste(binary_img, (x, y, nw, nh))

        # Compute tape length and print duration
        print_length = padded.size[1] * 0.149  # mm
        print(
            "Length of the printed tape:",
            "%.1f" % (print_length / 10),
            "cm = %.1f" % (print_length / 10 / 2.54),
            "in, printed in",
            "%.1f" % (print_length / 20),
            "sec."
        )
        print_length += (25 + 1)  # 2.5 cm of wasted tape before, 1 mm after
        print(
            "Length of the used tape (adding header and footer):",
            "%.1f" % (print_length / 10),
            "cm = %.1f" % (print_length / 10 / 2.54),
            "in, printed in",
            "%.1f" % (print_length / 20),
            "sec."
        )

        # Check max tape length
        if print_length > 499:
            print("Print length exceeding 49.9 cm = 19.6 in")
            quit()

        # Image save and show
        if args.save:
            print(f'Saving image "{args.save}".')
            image.save(args.save)
            if args.no_print:
                quit()
        if args.show:
            image.show()
            if not args.show_conv and args.no_print:
                quit()
        if args.show_conv:
            padded.show()
            if args.no_print:
                quit()

        data = padded.tobytes()

    # Similar to main() in labelmaker.py
    try:
        # Normalize COM port for Windows (COM10+ needs special handling)
        normalized_port = normalize_com_port(args.comport)
        ser = serial.Serial(normalized_port)
    except serial.SerialException:
        p.error(
            'Printer on Bluetooth serial port "'
            + args.comport
            + '" is unavailable or unreachable.'
        )
    except Exception as e:
        p.error(f'Error opening serial port: {e}')

    try:
        assert data is not None
        do_print_job(ser, args, data)
    finally:
        # Initialize
        reset_printer(ser)

if __name__ == "__main__":
    main()
