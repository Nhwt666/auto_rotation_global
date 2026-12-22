#import <UIKit/UIKit.h>
#import <WebKit/WebKit.h>

@interface AppDelegate : UIResponder <UIApplicationDelegate>
@property (strong, nonatomic) UIWindow *window;
@end

@interface ViewController : UIViewController
@property (nonatomic, strong) UITextField *field;
@property (nonatomic, strong) WKWebView *web;
@end

@implementation ViewController

- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = [UIColor colorWithRed:0.06 green:0.07 blue:0.09 alpha:1.0];
    UILayoutGuide *safe = self.view.safeAreaLayoutGuide;

    self.field = [[UITextField alloc] init];
    self.field.translatesAutoresizingMaskIntoConstraints = NO;
    self.field.borderStyle = UITextBorderStyleRoundedRect;
    self.field.font = [UIFont systemFontOfSize:15];
    self.field.placeholder = @"http://<PC-IP>:8765/";
    self.field.text = [[NSUserDefaults standardUserDefaults] stringForKey:@"serverURL"] ?: @"http://192.168.1.10:8765/";
    self.field.keyboardType = UIKeyboardTypeURL;
    self.field.autocapitalizationType = UITextAutocapitalizationTypeNone;
    self.field.autocorrectionType = UITextAutocorrectionTypeNo;
    self.field.backgroundColor = [UIColor whiteColor];
    [self.view addSubview:self.field];

    UIButton *btn = [UIButton buttonWithType:UIButtonTypeSystem];
    btn.translatesAutoresizingMaskIntoConstraints = NO;
    [btn setTitle:@"Connect" forState:UIControlStateNormal];
    btn.titleLabel.font = [UIFont systemFontOfSize:15 weight:UIFontWeightSemibold];
    [btn addTarget:self action:@selector(connect) forControlEvents:UIControlEventTouchUpInside];
    [self.view addSubview:btn];

    self.web = [[WKWebView alloc] init];
    self.web.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:self.web];

    [NSLayoutConstraint activateConstraints:@[
        [self.field.leadingAnchor constraintEqualToAnchor:safe.leadingAnchor constant:12],
        [self.field.topAnchor constraintEqualToAnchor:safe.topAnchor constant:8],
        [self.field.heightAnchor constraintEqualToConstant:38],
        [btn.leadingAnchor constraintEqualToAnchor:self.field.trailingAnchor constant:8],
        [btn.trailingAnchor constraintEqualToAnchor:safe.trailingAnchor constant:-12],
        [btn.centerYAnchor constraintEqualToAnchor:self.field.centerYAnchor],
        [btn.widthAnchor constraintEqualToConstant:78],
        [self.web.topAnchor constraintEqualToAnchor:self.field.bottomAnchor constant:8],
        [self.web.leadingAnchor constraintEqualToAnchor:self.view.leadingAnchor],
        [self.web.trailingAnchor constraintEqualToAnchor:self.view.trailingAnchor],
        [self.web.bottomAnchor constraintEqualToAnchor:self.view.bottomAnchor],
    ]];
    [self connect];
}

- (void)connect {
    NSString *s = [self.field.text stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if (s.length == 0) return;
    if (![s hasPrefix:@"http://"] && ![s hasPrefix:@"https://"]) s = [@"http://" stringByAppendingString:s];
    if (![s hasSuffix:@"/"]) s = [s stringByAppendingString:@"/"];
    self.field.text = s;
    [[NSUserDefaults standardUserDefaults] setObject:s forKey:@"serverURL"];
    NSURL *u = [NSURL URLWithString:s];
    if (u) [self.web loadRequest:[NSURLRequest requestWithURL:u]];
}

@end

@implementation AppDelegate
- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)launchOptions {
    self.window = [[UIWindow alloc] initWithFrame:[UIScreen mainScreen].bounds];
    ViewController *vc = [[ViewController alloc] init];
    self.window.rootViewController = vc;
    [self.window makeKeyAndVisible];
    return YES;
}
@end

int main(int argc, char * argv[]) {
    @autoreleasepool {
        return UIApplicationMain(argc, argv, nil, NSStringFromClass([AppDelegate class]));
    }
}